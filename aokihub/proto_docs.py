"""
aokihub protocol primer — explanatory text for the Protocol page.

This is documentation, not a client. It describes how game clients in general
are layered, using the mock protocol in mock_proto.py as the worked example.

Deliberately contains no Growtopia wire formats, opcode numbers, encryption
scheme, or endpoints. Those are not public and reproducing them is what makes a
tool a bot. The general structure below is public, textbook knowledge.
"""

INTRO = """\
How a game client is put together

Almost every online game client is the same four layers stacked up. If you
understand the layers, you understand any client — and you also understand why
"just a UI" is never just a UI.

    +-----------------------------------+
    |  script / automation API          |  <- what bot authors add
    +-----------------------------------+
    |  game logic + state               |
    +-----------------------------------+
    |  dispatch (opcode -> handler)     |
    +-----------------------------------+
    |  framing (length + opcode)        |
    +-----------------------------------+
    |  transport (TCP/TLS, or UDP)      |
    +-----------------------------------+

aokihub implements the bottom three layers over TCP on 127.0.0.1 only, with an
invented protocol. Nothing here can reach a real server.
"""

LAYERS = [
    ("1. Transport", """\
Bytes on a socket. TCP gives you an ordered byte stream and nothing else: no
message boundaries, no meaning. Everything above has to impose both.

Practical consequences you will hit immediately:
  * one send() is not one recv() — a 100-byte send can arrive as 40+60
  * two messages can arrive glued together
  * the peer can vanish at any byte offset

That is why the next layer exists."""),

    ("2. Framing", """\
You need to know where one message ends. Three common approaches:

  (a) length prefix        u32 length, then that many bytes   <- aokihub
  (b) delimiter            newline or NUL terminated
  (c) fixed size           every message the same length

aokihub uses (a) with a 6-byte header: u32 payload length + u16 opcode.

THE CRITICAL DETAIL: cap the length. A length prefix is attacker-controlled
input. If you trust it, `read(4)` followed by `read(declared_length)` lets a
peer make you allocate gigabytes ("length prefix" memory exhaustion). aokihub
checks the declared length against MAX_PAYLOAD *before* reading, in
read_message(). Every protocol you ever write needs that check."""),

    ("3. Dispatch", """\
Map opcode to a handler. The only interesting part is state: which messages are
allowed at which point in the session.

Ordering rules that matter:
  * LOGIN must be allowed pre-authentication
  * everything else must be rejected pre-authentication
  * a second LOGIN on an authenticated connection should be refused

aokihub enforces exactly this in MockServer._dispatch(): any opcode other than
LOGIN/BYE on an unauthenticated connection gets ERR_NOT_LOGGED_IN. Skipping
that check is one of the most common real bugs — it lets a client act before
proving who it is."""),

    ("4. Session and authentication", """\
The server issues a per-session value on successful login. aokihub hands back a
token string; real protocols hand back something the client must attach to
later messages.

Points worth internalising:
  * the token is the session, so it is a credential — never log it in full
  * "remember me" turns a session credential into a long-lived one
  * client-side checks are decoration; the server must enforce everything
  * hashing a password client-side does not help much if the hash is then
    replayable — that is just a different password

aokihub compares plaintext against an in-memory dict purely to keep the demo
readable. Do not copy that part into anything real."""),

    ("5. The layer bot authors add", """\
The top box in the diagram is where automation lives: a script API that drives
the same dispatch table a human's client uses. This is the whole difference
between a client and a bot — and it is why a "UI that connects to the server" is
not a neutral thing to build.

If a program can authenticate a session and send game actions, then it can play
the game for you. The label on the window does not change that."""),
]

AUTH_DEMO = """\
Try this on the Local Protocol page (Start server, then Connect):

  1. Connect, then click Ping before logging in
     -> ERROR "log in first". That is the dispatch ordering rule working.

  2. Log in as  demo / demo
     -> LOGIN_OK with a token. Only now do other opcodes work.

  3. Send a chat message
     -> CHAT_ECHO comes back with your own message prefixed by your name.

  4. Log in a second client with the same account
     -> the server allows it here; a real protocol would usually kick the
        first session. Note which behaviour you think is correct and why.

  5. Stop the server while the client is connected
     -> the client's next request fails. Decide how your client should surface
        that: retry, reconnect, or tell the user?

Every one of those decisions is something you would otherwise have to make
against a live server, where a mistake costs you an account.
"""

WHY_NOT_REAL = """\
Why this is not pointed at a real game

  * Terms of service. Third-party clients and automation are prohibited by
    essentially every online game. Enforcement is automated and the penalty is
    usually a permanent ban on the account — and often on the hardware or IP.

  * A live client is a working bot. There is no educational subset of "log in
    and act". The moment it can authenticate and send actions, it can play for
    you. That is the definition, independent of intent.

  * Protocol reverse engineering is also a security practice. The same skills
    are legitimate on your own services: understanding framing is how you find
    length-prefix overflows, and understanding dispatch ordering is how you
    find authentication bypasses.

  * You do not need the real server to learn any of this. Framing, ordering,
    session state and error handling are all protocol-independent. That is why
    aokihub invents one.
"""

DEFENSIVE_NOTES = """\
The same knowledge, turned around

If you are on the defending side — writing or reviewing a client, or analysing
someone else's — the checklist is the same list read backwards:

  * Is every length prefix validated against a maximum before allocation?
  * Is every opcode gated on the correct session state?
  * Can a re-sent or reordered message corrupt state?
  * Is the session token treated as a credential everywhere, including logs?
  * Is anything enforced only on the client?

Detecting third-party clients is a separate problem, and it is what the YARA
rules in detection/ are for. Behavioural signals (timing regularity, input that
is too perfect) tend to be more durable than signature matching.
"""
