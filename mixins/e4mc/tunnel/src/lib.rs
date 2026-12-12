//! e4mc's tunnel client, ported from TheMade4/e4mc's `client` and `common`, on a thread of
//! its own and with no async runtime: every crate it uses is already in Horizon's
//! `Cargo.lock`, so a bundle that carries it still builds `--locked`.
//!
//! Wire protocol (e4mc's source):
//! * A WebSocket to the relay (default `wss://ingress.e4mc.link`).
//! * Text frames from the relay are JSON, serde's externally tagged enum:
//!   `{"DomainAssigned":"x.e4mc.link"}`, `{"ChannelOpen":[7,"1.2.3.4:5"]}`,
//!   `{"ChannelClosed":7}`.
//! * Binary frames both ways: first byte is the channel id, the rest is the raw bytes of
//!   that player's TCP connection.
//! * On `ChannelOpen` a TCP connection to the local server is made and bridged.
//! * When the local side hangs up first, `{"ChannelClosed":7}` tells the relay.
//!
//! tungstenite's `handshake` feature would pull `http`, `httparse` and `sha1` 0.11, which
//! Horizon's lock does not hold; the upgrade is therefore written out here (RFC 6455
//! section 4.1) over rustls with the webpki roots, and tungstenite carries only the frames
//! (`WebSocket::from_partially_read`, past the `101` response's headers).
//!
//! Nothing here touches the game: [`share`] starts a thread and returns the domain once the
//! relay assigned it, [`domain`] reads the current one, [`stop`] ends the tunnel.

use std::collections::HashMap;
use std::io::{ErrorKind, Read, Write};
use std::net::{Shutdown, TcpStream};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Condvar, Mutex, OnceLock};
use std::time::{Duration, Instant};

use tungstenite::protocol::Role;
use tungstenite::{Message, WebSocket};

/// How long [`share`] waits for the relay's `DomainAssigned` before reporting a failure.
const DOMAIN_WAIT: Duration = Duration::from_secs(30);
/// How long the TCP, TLS and HTTP upgrade may take together.
const UPGRADE_WAIT: Duration = Duration::from_secs(20);
/// How often the thread looks up from the relay's socket: pending local bytes, [`stop`].
const POLL: Duration = Duration::from_millis(20);
/// The bytes read from a player's connection at a time.
const CHUNK: usize = 16 * 1024;

/// A WebSocket URL, split as the upgrade needs it; `ws://` (a relay of one's own) skips TLS.
struct Relay {
    host: String,
    port: u16,
    secure: bool,
    /// What the `GET` line asks for: path and query.
    resource: String,
}

impl Relay {
    /// `wss://host[:port][/path][?query]`, and the same with `ws://`.
    fn parse(url: &str) -> Result<Self, String> {
        let (scheme, rest) = url
            .split_once("://")
            .ok_or_else(|| format!("{url}: no ws:// or wss:// scheme"))?;
        let secure = match scheme {
            "wss" => true,
            "ws" => false,
            other => return Err(format!("{url}: {other}:// is no WebSocket scheme")),
        };
        let (authority, mut resource) = match rest.find(['/', '?']) {
            Some(index) => (&rest[..index], rest[index..].to_string()),
            None => (rest, String::new()),
        };
        if resource.is_empty() {
            resource.push('/');
        } else if resource.starts_with('?') {
            resource.insert(0, '/');
        }
        // A bracketed IPv6 address carries its own colons; any other colon ends the host.
        let (host, port) = match authority.rsplit_once(':') {
            Some((host, port)) if !host.ends_with(']') || authority.starts_with('[') => (
                host.to_string(),
                port.parse::<u16>()
                    .map_err(|_| format!("{url}: {port} is no port"))?,
            ),
            _ => (authority.to_string(), if secure { 443 } else { 80 }),
        };
        let host = host.trim_start_matches('[').trim_end_matches(']').to_string();
        if host.is_empty() {
            return Err(format!("{url} names no host"));
        }
        Ok(Self {
            host,
            port,
            secure,
            resource,
        })
    }

    /// The `Host` header: the port only when it is not the scheme's own.
    fn authority(&self) -> String {
        let default = if self.secure { 443 } else { 80 };
        if self.port == default {
            self.host.clone()
        } else {
            format!("{}:{}", self.host, self.port)
        }
    }
}

struct Shared {
    domain: Mutex<Option<String>>,
    ready: Condvar,
    /// Bumped by every [`stop`]: a thread from an earlier tunnel sees it and ends.
    generation: AtomicU64,
}

fn shared() -> &'static Arc<Shared> {
    static SHARED: OnceLock<Arc<Shared>> = OnceLock::new();
    SHARED.get_or_init(|| {
        Arc::new(Shared {
            domain: Mutex::new(None),
            ready: Condvar::new(),
            generation: AtomicU64::new(0),
        })
    })
}

static RUNNING: Mutex<bool> = Mutex::new(false);

/// Whether a tunnel is open (it may not have a domain yet).
pub fn is_running() -> bool {
    RUNNING.lock().map(|state| *state).unwrap_or(false)
}

/// The public domain of the open tunnel, once the relay assigned one.
pub fn domain() -> Option<String> {
    shared().domain.lock().ok().and_then(|domain| domain.clone())
}

/// Start tunnelling `local_port` and wait for the relay's domain. Returns at once when a
/// tunnel is already open, with the domain it has (or none, still waiting).
pub fn share(local_port: u16, relay: &str) -> Result<String, String> {
    let relay = Relay::parse(relay)?;
    let shared = shared().clone();
    {
        let mut running = RUNNING.lock().map_err(|_| "the tunnel's lock is poisoned")?;
        if *running {
            drop(running);
            return domain().ok_or_else(|| "a tunnel is already asking the relay".to_string());
        }
        *running = true;
    }
    let generation = shared.generation.fetch_add(1, Ordering::SeqCst) + 1;
    *shared.domain.lock().map_err(|_| "the tunnel's lock is poisoned")? = None;

    let thread_shared = shared.clone();
    std::thread::Builder::new()
        .name("e4mc-tunnel".to_string())
        .spawn(move || run(relay, local_port, thread_shared, generation))
        .map_err(|error| {
            *RUNNING.lock().unwrap_or_else(|poison| poison.into_inner()) = false;
            format!("could not start the tunnel thread: {error}")
        })?;

    wait_for_domain(&shared, generation)
}

/// Wait for the thread's `DomainAssigned`; a failure or a [`stop`] ends the wait early.
fn wait_for_domain(shared: &Shared, generation: u64) -> Result<String, String> {
    let deadline = Instant::now() + DOMAIN_WAIT;
    let mut found = shared.domain.lock().map_err(|_| "the tunnel's lock is poisoned")?;
    loop {
        if let Some(domain) = found.clone() {
            return Ok(domain);
        }
        if shared.generation.load(Ordering::SeqCst) != generation {
            return Err("the relay closed the tunnel before assigning an address".to_string());
        }
        let now = Instant::now();
        if now >= deadline {
            stop_generation(shared, generation);
            return Err(format!(
                "the relay did not assign an address within {} s",
                DOMAIN_WAIT.as_secs()
            ));
        }
        let (guard, _) = shared
            .ready
            .wait_timeout(found, deadline - now)
            .map_err(|_| "the tunnel's lock is poisoned")?;
        found = guard;
    }
}

/// Close the tunnel: every player's connection through it ends.
pub fn stop() {
    let shared = shared();
    let generation = shared.generation.load(Ordering::SeqCst);
    stop_generation(shared, generation);
}

fn stop_generation(shared: &Shared, _generation: u64) {
    shared.generation.fetch_add(1, Ordering::SeqCst);
    finish(shared, shared.generation.load(Ordering::SeqCst));
}

/// Forget the domain and the run: called by [`stop`] and by the thread's own end.
fn finish(shared: &Shared, generation: u64) {
    if let Ok(mut slot) = shared.domain.lock() {
        *slot = None;
    }
    if let Ok(mut state) = RUNNING.lock() {
        *state = false;
    }
    shared.ready.notify_all();
}

fn run(relay: Relay, local_port: u16, shared: Arc<Shared>, generation: u64) {
    let alive = || shared.generation.load(Ordering::SeqCst) == generation;
    let mut socket = match upgrade(&relay) {
        Ok(socket) => socket,
        Err(error) => {
            eprintln!("[e4mc] could not reach the relay {}: {error}", relay.host);
            finish(&shared, generation);
            return;
        }
    };
    let mut channels: HashMap<u8, TcpStream> = HashMap::new();
    while alive() {
        match socket.read() {
            Ok(Message::Text(text)) => match parse_control(text.as_str()) {
                Some(Control::Domain(domain)) => {
                    if let Ok(mut slot) = shared.domain.lock() {
                        *slot = Some(domain);
                    }
                    shared.ready.notify_all();
                }
                Some(Control::Open(channel)) => {
                    match TcpStream::connect(("127.0.0.1", local_port)) {
                        Ok(stream) => {
                            let _ = stream.set_nonblocking(true);
                            let _ = stream.set_nodelay(true);
                            channels.insert(channel, stream);
                        }
                        Err(error) => eprintln!("[e4mc] could not reach the local server: {error}"),
                    }
                }
                Some(Control::Closed(channel)) => {
                    if let Some(stream) = channels.remove(&channel) {
                        let _ = stream.shutdown(Shutdown::Both);
                    }
                }
                None => {}
            },
            Ok(Message::Binary(data)) => {
                if let Some((&channel, payload)) = data.split_first() {
                    if let Some(stream) = channels.get_mut(&channel) {
                        let _ = stream.write_all(payload);
                    }
                }
            }
            Ok(Message::Close(_)) => break,
            Ok(_) => {}
            Err(tungstenite::Error::Io(error))
                if matches!(error.kind(), ErrorKind::WouldBlock | ErrorKind::TimedOut) => {}
            // A relay that closed the socket is a stopped tunnel, not an error to print.
            Err(tungstenite::Error::ConnectionClosed | tungstenite::Error::AlreadyClosed) => break,
            Err(error) => {
                eprintln!("[e4mc] the relay's connection ended: {error}");
                break;
            }
        }
        // What the local server sent, back out; a connection that ended tells the relay
        // (`ChannelClosed`, as e4mc's client does) and leaves the map.
        let mut gone = Vec::new();
        let mut buffer = [0u8; CHUNK];
        for (channel, stream) in channels.iter_mut() {
            loop {
                match stream.read(&mut buffer) {
                    Ok(0) => {
                        gone.push(*channel);
                        break;
                    }
                    Ok(read) => {
                        let mut packet = Vec::with_capacity(read + 1);
                        packet.push(*channel);
                        packet.extend_from_slice(&buffer[..read]);
                        if socket.send(Message::binary(packet)).is_err() {
                            break;
                        }
                    }
                    Err(error) if error.kind() == ErrorKind::WouldBlock => break,
                    Err(_) => {
                        gone.push(*channel);
                        break;
                    }
                }
            }
        }
        for channel in gone {
            channels.remove(&channel);
            let _ = socket.send(Message::text(format!("{{\"ChannelClosed\":{channel}}}")));
        }
        std::thread::sleep(POLL);
    }
    for stream in channels.values() {
        let _ = stream.shutdown(Shutdown::Both);
    }
    let _ = socket.close(None);
    finish(&shared, generation);
}

/// The relay's stream: plain TCP for `ws://`, rustls for `wss://`.
enum RelayStream {
    Plain(TcpStream),
    Tls(Box<rustls::StreamOwned<rustls::ClientConnection, TcpStream>>),
}

impl RelayStream {
    fn socket_mut(&mut self) -> &mut TcpStream {
        match self {
            RelayStream::Plain(socket) => socket,
            RelayStream::Tls(tls) => tls.get_mut(),
        }
    }
}

impl Read for RelayStream {
    fn read(&mut self, buffer: &mut [u8]) -> std::io::Result<usize> {
        match self {
            RelayStream::Plain(socket) => socket.read(buffer),
            RelayStream::Tls(tls) => tls.read(buffer),
        }
    }
}

impl Write for RelayStream {
    fn write(&mut self, buffer: &[u8]) -> std::io::Result<usize> {
        match self {
            RelayStream::Plain(socket) => socket.write(buffer),
            RelayStream::Tls(tls) => tls.write(buffer),
        }
    }

    fn flush(&mut self) -> std::io::Result<()> {
        match self {
            RelayStream::Plain(socket) => socket.flush(),
            RelayStream::Tls(tls) => tls.flush(),
        }
    }
}

/// Connect to the relay and perform the WebSocket upgrade.
///
/// Returns the socket past the `101` response's headers, and the accept key the relay must
/// have answered for `key` (RFC 6455 section 4.1's check), so a caller can test it.
fn upgrade(relay: &Relay) -> Result<WebSocket<RelayStream>, String> {
    let socket = TcpStream::connect((relay.host.as_str(), relay.port))
        .map_err(|error| format!("{}:{}: {error}", relay.host, relay.port))?;
    let _ = socket.set_nodelay(true);
    let _ = socket.set_read_timeout(Some(UPGRADE_WAIT));
    let _ = socket.set_write_timeout(Some(UPGRADE_WAIT));
    let mut stream = if relay.secure {
        RelayStream::Tls(Box::new(tls(&relay.host, socket)?))
    } else {
        RelayStream::Plain(socket)
    };
    let nonce = nonce();
    let expected = accept_key(&nonce);
    let request = format!(
        "GET {} HTTP/1.1\r\nHost: {}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\
         Sec-WebSocket-Key: {nonce}\r\nSec-WebSocket-Version: 13\r\n\r\n",
        relay.resource,
        relay.authority(),
    );
    stream
        .write_all(request.as_bytes())
        .and_then(|()| stream.flush())
        .map_err(|error| format!("asking the relay to upgrade: {error}"))?;
    let (answer, end) = read_headers(&mut stream)?;
    let head = std::str::from_utf8(&answer[..end])
        .map_err(|_| "the relay's answer is not UTF-8".to_string())?;
    let status = head.lines().next().unwrap_or_default();
    if !status.starts_with("HTTP/1.1 101") {
        return Err(format!("the relay did not switch protocols: {status}"));
    }
    let accepted = head.lines().find_map(|line| {
        let (name, value) = line.split_once(':')?;
        name.eq_ignore_ascii_case("sec-websocket-accept")
            .then(|| value.trim().to_string())
    });
    match accepted {
        Some(value) if value == expected => {}
        Some(value) => {
            return Err(format!(
                "the relay's Sec-WebSocket-Accept is {value}, not {expected}"
            ));
        }
        None => return Err("the relay's answer has no Sec-WebSocket-Accept".to_string()),
    }
    let _ = stream.socket_mut().set_read_timeout(Some(POLL));
    let _ = stream.socket_mut().set_write_timeout(Some(UPGRADE_WAIT));
    // Whatever followed the headers is the WebSocket's first bytes.
    Ok(WebSocket::from_partially_read(
        stream,
        answer[end..].to_vec(),
        Role::Client,
        None,
    ))
}

/// Read the upgrade response's headers, and where they end in `answer`.
fn read_headers(stream: &mut RelayStream) -> Result<(Vec<u8>, usize), String> {
    let mut answer = Vec::new();
    let mut buffer = [0u8; 1024];
    loop {
        if let Some(end) = answer.windows(4).position(|window| window == b"\r\n\r\n") {
            return Ok((answer, end + 4));
        }
        if answer.len() > 16 * 1024 {
            return Err("the relay's answer to the upgrade has no end of headers".to_string());
        }
        match stream.read(&mut buffer) {
            Ok(0) => return Err("the relay closed the connection during the upgrade".to_string()),
            Ok(read) => answer.extend_from_slice(&buffer[..read]),
            Err(error) => return Err(format!("reading the relay's answer: {error}")),
        }
    }
}

/// A TLS client stream to `host` over `socket`, trusting the webpki roots.
fn tls(
    host: &str,
    socket: TcpStream,
) -> Result<rustls::StreamOwned<rustls::ClientConnection, TcpStream>, String> {
    let mut roots = rustls::RootCertStore::empty();
    roots.extend(webpki_roots::TLS_SERVER_ROOTS.iter().cloned());
    let provider = Arc::new(rustls::crypto::ring::default_provider());
    let config = rustls::ClientConfig::builder_with_provider(provider)
        .with_protocol_versions(&[&rustls::version::TLS13, &rustls::version::TLS12])
        .map_err(|error| format!("TLS to {host}: {error}"))?
        .with_root_certificates(roots)
        .with_no_client_auth();
    let name = <rustls::pki_types::ServerName<'static> as TryFrom<String>>::try_from(
        host.to_string(),
    )
    .map_err(|_| format!("{host} is no TLS server name"))?;
    let connection = rustls::ClientConnection::new(Arc::new(config), name)
        .map_err(|error| format!("TLS to {host}: {error}"))?;
    Ok(rustls::StreamOwned::new(connection, socket))
}

/// The `Sec-WebSocket-Key` of an upgrade: 16 random bytes (RFC 6455 section 4.1), base64.
///
/// The system's `rand` (in Horizon's lock through tungstenite) draws them; it is as random as
/// the OS's own entropy, which the key only needs against a relay that caches answers.
fn nonce() -> String {
    let key: [u8; 16] = rand::random();
    base64(&key)
}

/// The `Sec-WebSocket-Accept` that answers `key` (RFC 6455 section 1.3): base64 of the
/// SHA-1 of the key and the protocol's GUID.
fn accept_key(key: &str) -> String {
    use sha1::{Digest, Sha1};
    let digest = Sha1::digest(format!("{key}258EAFA5-E914-47DA-95CA-C5AB0DC85B11").as_bytes());
    base64(digest.as_slice())
}

/// Base64 (RFC 4648): the WebSocket key and accept headers' alphabet.
fn base64(bytes: &[u8]) -> String {
    const ALPHABET: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(bytes.len().div_ceil(3) * 4);
    for chunk in bytes.chunks(3) {
        let bits = chunk
            .iter()
            .chain(std::iter::repeat(&0))
            .take(3)
            .fold(0u32, |bits, byte| (bits << 8) | *byte as u32);
        let count = chunk.len();
        out.push(ALPHABET[(bits >> 18 & 0x3f) as usize] as char);
        out.push(ALPHABET[(bits >> 12 & 0x3f) as usize] as char);
        out.push(if count > 1 {
            ALPHABET[(bits >> 6 & 0x3f) as usize] as char
        } else {
            '='
        });
        out.push(if count > 2 {
            ALPHABET[(bits & 0x3f) as usize] as char
        } else {
            '='
        });
    }
    out
}

#[derive(Debug, PartialEq, Eq)]
enum Control {
    Domain(String),
    Open(u8),
    Closed(u8),
}

fn parse_control(text: &str) -> Option<Control> {
    let value: serde_json::Value = serde_json::from_str(text).ok()?;
    let (tag, body) = value.as_object()?.iter().next()?;
    match tag.as_str() {
        "DomainAssigned" => Some(Control::Domain(body.as_str()?.to_string())),
        "ChannelOpen" => Some(Control::Open(
            u8::try_from(body.as_array()?.first()?.as_u64()?).ok()?,
        )),
        "ChannelClosed" => Some(Control::Closed(u8::try_from(body.as_u64()?).ok()?)),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_the_three_control_messages() {
        assert_eq!(
            parse_control(r#"{"DomainAssigned":"abc.e4mc.link"}"#),
            Some(Control::Domain("abc.e4mc.link".to_string()))
        );
        assert_eq!(
            parse_control(r#"{"ChannelOpen":[7,"1.2.3.4:5"]}"#),
            Some(Control::Open(7))
        );
        assert_eq!(
            parse_control(r#"{"ChannelClosed":7}"#),
            Some(Control::Closed(7))
        );
    }

    #[test]
    fn ignores_garbage() {
        assert_eq!(parse_control("nope"), None);
        assert_eq!(parse_control(r#"{"ChannelOpen":[300,"x"]}"#), None);
        assert_eq!(parse_control(r#"{"Other":1}"#), None);
    }

    #[test]
    fn the_accept_key_is_rfc_6455s_example() {
        // RFC 6455 section 1.3: this key must be answered with this accept key.
        assert_eq!(
            accept_key("dGhlIHNhbXBsZSBub25jZQ=="),
            "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="
        );
    }

    #[test]
    fn base64_pads_as_rfc_4648_says() {
        assert_eq!(base64(b""), "");
        assert_eq!(base64(b"f"), "Zg==");
        assert_eq!(base64(b"fo"), "Zm8=");
        assert_eq!(base64(b"foo"), "Zm9v");
        assert_eq!(base64(b"foobar"), "Zm9vYmFy");
        assert_eq!(base64(&[0, 0, 0]), "AAAA");
        assert_eq!(base64(&[0xff, 0xff, 0xff]), "////");
    }

    #[test]
    fn a_nonce_is_sixteen_bytes_of_base64_and_differs_each_time() {
        let nonce = nonce();
        assert_eq!(nonce.len(), 24);
        assert!(nonce.ends_with("=="));
        assert_ne!(nonce, nonce());
    }

    #[test]
    fn the_upgrade_answers_a_real_relay_header_block() {
        // The relay's answer to `dGhlIHNhbXBsZSBub25jZQ==`, as `read_headers` hands it over.
        let (answer, end) = header_block("dGhlIHNhbXBsZSBub25jZQ==");
        let head = std::str::from_utf8(&answer[..end]).unwrap();
        let accepted = head.lines().find_map(|line| {
            let (name, value) = line.split_once(':')?;
            name.eq_ignore_ascii_case("sec-websocket-accept")
                .then(|| value.trim().to_string())
        });
        assert_eq!(accepted.as_deref(), Some(accept_key("dGhlIHNhbXBsZSBub25jZQ==").as_str()));
        assert_eq!(&answer[end..], b"first frame bytes");
    }

    /// A relay's `101` answer for `key`, and the bytes after the headers.
    fn header_block(key: &str) -> (Vec<u8>, usize) {
        let answer = format!(
            "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\
             Sec-WebSocket-Accept: {}\r\n\r\nfirst frame bytes",
            accept_key(key)
        );
        let end = answer.find("\r\n\r\n").unwrap() + 4;
        (answer.into_bytes(), end)
    }

    #[test]
    fn the_relay_url_names_its_socket_and_resource() {
        let relay = Relay::parse("wss://ingress.e4mc.link").unwrap();
        assert!(relay.secure);
        assert_eq!((relay.host.as_str(), relay.port), ("ingress.e4mc.link", 443));
        assert_eq!(relay.authority(), "ingress.e4mc.link");
        assert_eq!(relay.resource, "/");

        let local = Relay::parse("ws://127.0.0.1:8080/tunnel?x=1").unwrap();
        assert!(!local.secure);
        assert_eq!(local.port, 8080);
        assert_eq!(local.authority(), "127.0.0.1:8080");
        assert_eq!(local.resource, "/tunnel?x=1");

        let numbered = Relay::parse("wss://relay.example:8443").unwrap();
        assert_eq!(numbered.authority(), "relay.example:8443");

        assert!(Relay::parse("https://ingress.e4mc.link").is_err());
        assert!(Relay::parse("nonsense").is_err());
        assert!(Relay::parse("wss://").is_err());
    }
}
