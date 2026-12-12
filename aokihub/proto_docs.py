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

# --------------------------------------------------------------------------- #
# Detection — how third-party clients are actually identified
# --------------------------------------------------------------------------- #
DETECTION_INTRO = """\
Detecting a third-party client is a different problem from blocking one.

Blocking (server-side) asks: should this message be honoured? Detection
(client-side or telemetry-side) asks: is this stream of messages coming from
something that is not a human with the official client?

They fail differently. Blocking is exact — you own the server. Detection is
probabilistic — you own only observations. That is why detection is where the
false positives live, and why "behaviour" beats "signature".

The rule that matters: the official client is not your baseline. You cannot
detect a third-party client by comparing to what the official one "normally
sends", because the third-party client can send exactly the same bytes. You
detect it by looking at what a *human driving the official client* cannot do.
"""

DETECTION_SIGNALS = [
    ("Timing regularity", """\
Humans are sloppy. Bot clients are not.

A human clicking ranks items in an inventory produces inter-event gaps with a
right-skewed distribution: a fast median, a long tail of "got distracted".
Automation produces a distribution clustered tightly around its configured
delay, with a short tail — often approaching a uniform or normal distribution
around the mean.

What you measure:
  * the variance of inter-arrival times between actions
  * entropy of those intervals (low entropy = too regular)
  * whether gaps collapse to a constant when the client "thinks"

Why this beats a signature: it is in the packet timing, not the packet bytes.
A client can re-encode its payload freely; it cannot hide that it never
hesitates.

Limits, and be honest about them:
  * a good bot injects jitter, and then this signal weakens fast
  * a human on a macro, or a very fast gamer, looks regular too
  * slow-day, high-load, or pathologically deterministic players false-positive
"""),

    ("Input that human hands cannot produce", """\
Some actions are physically impossible for a hand on a normal input device:

  * two simultaneous, exactly-timed clicks on different screen regions
  * movement paths that are too smooth or too angular — a spline a finger
    cannot draw, or a grid a human cannot snap to perfectly every time
  * sub-frame reaction times to events the player could not have seen yet
  * keystrokes with zero dwell time (press and release in the same tick)

This is the most reliable class, because the official input pipeline cannot
generate it. It is also the class a "humaniser" layer spends most effort
faking, and the fakes show up as a different anomaly: *distributions that are
too clean*. Real humanness is messier than simulated humanness.

What you measure:
  * concurrent input impossible on the device
  * deviation of a movement path from a plausible human trace
  * reaction time against the smallest physically possible value
"""),

    ("Behavioural invariants the client cannot obey", """\
Every client has to make choices the official one never has to. The decisions
show up as impossible *combinations*:

  * actions that require knowledge the client could not have (perfect
    prediction, instant path around an unseen obstacle)
  * a state machine that skips a state a human always passes through (e.g.
    equipping something without it having been selected)
  * operations at a rate that outruns the server's own processing, forced by
    the client batching work a human queues up

This is where "structure" beats "signature": the payload can be anything, but
the *sequence of states* the client drives the server into is constrained.

What you measure:
  * transitions between states the official state machine does not permit
  * request rates relative to what the server will accept from a human-paced
    session
"""),

    ("Static structure, for when you have the binary", """\
If you have the client binary in hand — a quarantine directory, a submission —
this is where YARA lives. The signals there are structural:

  * executable is packed (Themida and friends) and then unpacks at runtime
  * imports that no game should need: packet-capture APIs, injected DLLs,
    a scripting runtime for automation
  * strings or sections pointing at automation ("walkTo", "farming",
    "auto-"), or a config schema for delays and jitter
  * a second process that injects / hooks the official one

This is concentric with detection but not a substitute for it. Static catches
distribution; behaviour catches *use*. A new build with two bytes changed
evades the first and not the second.
"""),
]

DETECTION_PLAYBOOK = """\
An honest detection playbook

You cannot get to a reliable detector without going through these steps, in
this order. Skipping any of them produces something that catches obvious bots
and bans innocent players at a rate you cannot justify.

  1. Build a labelled dataset. Real official-client sessions, and real bot
     sessions. You need both. "Sessions I suspect are bots" is not a label;
     you will train to your suspicion.

  2. Find features, not signatures. Start with the timing variance you can
     measure unambiguously — it is cheap and it is honest. Add behavioural
     invariants once you have a way to test them on recorded sessions.

  3. Measure your false-positive rate before you deploy. You want a number:
     "out of N thousand official sessions, M flagged". If you cannot produce
     that number, your detector is not ready.

  4. Report, do not enforce, first. A detector that only *reports* can be
     audited. One that *bans* is a black box wielding an account ban.

  5. Deploy narrowly. One game mode, one action type. Behavioural detection
     is per-mode because "human timing" differs enormously between modes.

What not to do:
  * do not detect by payload signature alone — a client can re-encode
  * do not use "too good" as a proxy — some players are that good
  * do not ship without a false-positive estimate
  * do not let a detector become a ban button before it has been audited
"""

DETECTION_ETHICS = """\
Where the line sits

Studying detection means studying the attacker — and the same knowledge that
lets you detect a client also lets you evade it. Two things keep this on the
right side of the line:

  * Direction. Reading a protocol you *own* (or a lab protocol you built) to
    make your own client better is defence. Reading a protocol to make a
    client act for a player is the thing every game's ToS forbids, and it is
    what this repository does not do.

  * Authority. You have no authority over Growtopia's servers, or anyone
    else's. You have full authority over code you wrote and a server on
    127.0.0.1. That is why the practice in this repo happens on loopback: the
    only server you can legitimately practice detecting against is one you
    own.

With that framing: the timing variance and input-feasibility signals above are
exactly what you would compute on any recorded session — including the mock
server's own traffic, which is what fuzz.py exercises. Learn the method here,
where a mistake costs a lab result, not someone's account.
"""
