from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

OUT = Path(__file__).with_name("BACKEND_APPLICATION_OVERVIEW.docx")
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
XML = "http://www.w3.org/XML/1998/namespace"


def el(tag, attrs=None, children=""):
    attrs = attrs or {}
    attr_text = "".join(f' {k}="{escape(str(v), {chr(34): "&quot;"})}"' for k, v in attrs.items())
    return f"<{tag}{attr_text}>{children}</{tag}>"


def wtag(name):
    return f"w:{name}"


def run(text, bold=False, size=21, color="243247", font="Aptos"):
    rp = ""
    rp += el("w:rFonts", {"w:ascii": font, "w:hAnsi": font, "w:eastAsia": font})
    rp += el("w:sz", {"w:val": size}) + el("w:szCs", {"w:val": size})
    rp += el("w:color", {"w:val": color})
    if bold:
        rp += "<w:b/>"
    return el("w:r", {}, el("w:rPr", {}, rp) + el("w:t", {"xml:space": "preserve"}, escape(str(text))))


def para(text="", style=None, bold=False, size=21, color="243247", align=None, before=0, after=120, keep=False):
    ppr = ""
    if style:
        ppr += el("w:pStyle", {"w:val": style})
    if align:
        ppr += el("w:jc", {"w:val": align})
    ppr += el("w:spacing", {"w:before": before, "w:after": after, "w:line": 280, "w:lineRule": "auto"})
    if keep:
        ppr += "<w:keepNext/>"
    return el("w:p", {}, el("w:pPr", {}, ppr) + (run(text, bold, size, color) if text else ""))


def cell(text, fill="F3F6FA", bold=False, color="243247", width=9000, size=20):
    tcpr = el("w:tcW", {"w:w": width, "w:type": "dxa"})
    tcpr += el("w:shd", {"w:fill": fill, "w:val": "clear"})
    tcpr += el("w:tcMar", {}, el("w:top", {"w:w": 100, "w:type": "dxa"}) + el("w:start", {"w:w": 140, "w:type": "dxa"}) + el("w:bottom", {"w:w": 100, "w:type": "dxa"}) + el("w:end", {"w:w": 140, "w:type": "dxa"}))
    return el("w:tc", {}, el("w:tcPr", {}, tcpr) + para(text, bold=bold, size=size, color=color, after=0))


def table(rows, widths=None, header=True, font_size=19):
    if not rows:
        return ""
    cols = len(rows[0])
    widths = widths or [9360 // cols] * cols
    tblpr = el("w:tblW", {"w:w": 9360, "w:type": "dxa"})
    tblpr += el("w:tblLayout", {"w:type": "fixed"})
    borders = "".join(el(f"w:{edge}", {"w:val": "single", "w:sz": 4, "w:space": 0, "w:color": "D8E0EA"}) for edge in ("top", "left", "bottom", "right", "insideH", "insideV"))
    tblpr += el("w:tblBorders", {}, borders)
    grid = el("w:tblGrid", {}, "".join(el("w:gridCol", {"w:w": w}) for w in widths))
    trlist = []
    for ri, row in enumerate(rows):
        cells = "".join(cell(value, "17365D" if header and ri == 0 else ("F3F6FA" if ri % 2 else "FFFFFF"), header and ri == 0, "FFFFFF" if header and ri == 0 else "243247", widths[i], font_size) for i, value in enumerate(row))
        trlist.append(el("w:tr", {}, cells))
    return el("w:tbl", {}, el("w:tblPr", {}, tblpr) + grid + "".join(trlist))


def heading(text, level=1):
    return para(text, style=f"Heading{level}", bold=True, size=32 if level == 1 else 25, color="17365D", before=220 if level == 1 else 160, after=100, keep=True)


def bullets(items):
    return "".join(para("•  " + item, size=20, after=55) for item in items)


def flow(title, nodes, note=None):
    s = heading(title, 2)
    for i, n in enumerate(nodes):
        s += table([[n]], widths=[9360], header=False, font_size=20)
        if i < len(nodes) - 1:
            s += para("↓", size=22, bold=True, color="2878A5", align="center", after=10)
    if note:
        s += para(note, size=18, color="566579", after=130)
    return s


def build_body():
    b = ""
    b += para("BOLD AMC | BACKEND APPLICATION", size=16, bold=True, color="2878A5", after=150)
    b += para("System Overview, Data Flows & Workflows", size=38, bold=True, color="17365D", after=180)
    b += para("As-built documentation based on the repository implementation", size=23, color="566579", after=80)
    b += para(f"Prepared {date(2026, 12, 14).strftime('%d %B %Y')}  •  FastAPI / SQLAlchemy / asyncio", size=18, color="566579", after=380)
    b += table([["Document purpose", "Describe the current backend architecture, data flows, APIs, scheduled jobs, and operational workflows. This document records implemented behavior; planned integrations are called out explicitly." ]], widths=[2200, 7160], header=False, font_size=20)
    b += heading("1. Executive overview")
    b += para("The application is a FastAPI backend for customer accounts, market instruments, research calls, segment subscriptions, saved market scanners, and signal-only algos. SQLAlchemy async sessions persist application data. Alembic manages schema changes. An in-process asyncio scheduler runs RA price, signal, instrument synchronization, and scanner/algo refresh loops.")
    b += bullets([
        "Customer APIs authenticate with bearer access tokens; subscriptions can gate live call visibility by market segment.",
        "The RA engine uses Angel One SmartAPI for candles and quotes, creates research calls, and tracks live calls through exit rules.",
        "Saved scanners filter the instrument catalog, request quote snapshots, apply criteria, and persist run snapshots.",
        "Algos transform scanner snapshots into signal records. Current execution mode is signal_only; orders are not submitted.",
        "Admin operations use a separate X-Admin-Key and support call review, engine operations, subscription administration, and historical backfill.",
    ])
    b += heading("2. System context and DFD")
    b += para("DFD context view: external actors and providers exchange data with the backend. The database is the persistent system of record; the Angel One API and instrument master are external data sources.")
    b += table([
        ["External entity / store", "Data entering backend", "Data leaving backend"],
        ["Customer application", "Signup/login, bearer-authenticated profile, calls, subscriptions, scanner and algo requests", "Tokens, profile, approved calls, plans, access-limited history, scanner/algo results"],
        ["Administrator / operator", "Admin key, review decisions, manual calls, subscription changes, engine/backfill commands", "Review queue, status, audit result, backfill progress, admin reports"],
        ["Angel One SmartAPI", "JWT session, quote snapshots, LTP quotes, historical OHLCV candles", "Login, quote, and candle requests with instrument tokens and intervals"],
        ["Instrument master source", "Daily provider snapshot of equity and derivatives instruments", "HTTP download request"],
        ["SQL database", "Persisted users, preferences, instruments, calls/legs, subscriptions, scanners/runs, algos/runs", "Queries and transactions from API and background jobs"],
    ], widths=[2300, 3530, 3530], font_size=17)
    b += heading("2.1 DFD Level 1 — major processes", 2)
    b += table([
        ["Process", "Inputs", "Outputs / stores"],
        ["P1 Identity & profile", "Credentials, signup/reset payloads, access/refresh tokens", "User, preferences, OTP/reset records; access and refresh tokens"],
        ["P2 Subscription & entitlement", "Plan checkout, subscription state, segment request", "Plan/subscription rows; entitlement decision for live calls"],
        ["P3 Calls & instruments API", "Call filters, instrument lookup", "Approved call list, instrument data; reads Instrument, Call, CallLeg"],
        ["P4 RA signal engine", "Targets, market session, instruments, candles and LTP", "Call and leg rows, pending/approved status, signal run summary"],
        ["P5 Price tracker", "Live call legs and provider LTP", "Updated prices, P&L, exits, expired pending-call status"],
        ["P6 Scanner & algo", "Scanner criteria, instrument catalog, quote snapshot, algo config", "ScannerRun snapshots and AlgoRun signal records"],
        ["P7 Admin & backfill", "Admin key, review/edit/exit/backfill requests", "Call/subscription changes, audit logs, simulated historical calls and progress"],
        ["P8 Instrument sync", "Provider master snapshot", "Normalized/upserted Instrument rows; stale records deactivated"],
    ], widths=[2050, 3500, 3810], font_size=17)
    b += para("Primary data stores: User and UserPreference; Instrument; Call and CallLeg; SubscriptionPlan and UserSubscription; Scanner and ScannerRun; Algo and AlgoRun; auth refresh/reset records. See app/modules and app/db/model_registry.py for the ORM model registry.", size=19)

    b += heading("3. Application request lifecycle")
    b += flow("3.1 API startup and request handling", [
        "Process starts → FastAPI lifespan configures RA logging and obtains the singleton engine.",
        "Engine starts in-process asyncio jobs according to RA_ENABLED and RA_SCANNER_AUTO_REFRESH_ENABLED.",
        "HTTP request reaches /health or /api/v1/*; middleware records method, path, status, and duration.",
        "For protected /api/v1 routes, middleware validates bearer access token, token type, UUID subject, and active user record.",
        "Route handler calls service layer with an async SQLAlchemy session and/or external provider client.",
        "Response returns; API middleware logs outcome. Shutdown cancels scheduled tasks.",
    ], "The auth allowlist includes signup, login, refresh, forgot-password, verify-otp, and reset-password. Other API paths require bearer authentication at middleware, even where a route dependency is optional.")
    b += heading("3.2 Authentication and account workflows", 2)
    b += table([
        ["Workflow", "Current behavior"],
        ["Signup", "Create user and initial preferences; conflicting identity returns 409."],
        ["Login", "Validate credentials and issue access/refresh tokens."],
        ["Refresh / logout", "Refresh exchanges a valid refresh token; logout revokes the submitted refresh token for the authenticated user."],
        ["Password reset", "Forgot password requests OTP; verify OTP returns reset authorization; reset sets a new password."],
        ["Profile", "Authenticated customer reads, patches profile/preferences, or deletes account after current-password check."],
    ], widths=[2200, 7160], font_size=19)
    b += flow("3.3 Subscription and call access", [
        "Customer authenticates → requests /instruments/equity, /fo, or /commodities.",
        "Subscription dependency checks SUBSCRIPTIONS_ENFORCED and active entitlement for the requested segment.",
        "Entitled (or enforcement disabled): approved live and exited calls can be returned.",
        "Not entitled: the route forces status=exited and returns approved exited history.",
        "Customer can browse active plans and POST checkout; development_auto activates immediately, provider mode records pending state.",
    ], "A payment-provider checkout and verified payment webhook are not implemented. development_auto bypasses payment and is for development only.")

    b += heading("4. Research calls and RA engine")
    b += para("The RA engine is process-local and uses a shared Angel One client with login, quote, and candle throttles. Current configured target lists and market hours are in app/modules/ra/engine/config.py. Signals are deterministic rule-based evaluations of configured candle profiles (EMA trend, RSI, ATR, and profile-specific distances).")
    b += table([
        ["Loop", "Default behavior", "Core responsibility"],
        ["Price loop", "20 seconds when a market is open; 600 seconds when closed", "Quote live pending/approved call legs, persist current prices, evaluate exits and pending TTL."],
        ["Signal loop", "Every 900 seconds", "For each open entry-window segment, scan targets and create valid calls."],
        ["Instrument sync", "On startup and every 24 hours; hourly retry after failure", "Download, validate, normalize, and transactionally apply instrument master snapshot."],
        ["Scanner/algo loop", "Default 60 seconds after each completed cycle", "Refresh active scanners, then create active algo runs from same-cycle snapshots or stale fallback."],
    ], widths=[1900, 2550, 4910], font_size=18)
    b += flow("4.1 Automated signal generation", [
        "Check segment entry hours, max new calls per run, and max live calls per segment.",
        "Resolve tradable instrument and signal reference; reject missing instruments or recent duplicate calls.",
        "Request historical candles for the configured lookback and interval; reject empty or stale data unless force=true.",
        "Evaluate profile rules; reject no-signal outcomes and cash-market short signals.",
        "Fetch LTP; for option targets resolve ATM option and fetch option LTP.",
        "Calculate entry, target, stop, and tick rounding; reject invalid levels.",
        "Create call + legs as approved when RA_AUTO_APPROVE=true, otherwise pending for admin review.",
        "Continue scanning remaining targets after per-target errors; return scanned, created, skipped, and errors.",
    ])
    b += table([
        ["Decision", "Outcome"],
        ["Pending approval", "Price tracker updates current prices. Admin can approve/reject. Pending rows are rejected after RA_PENDING_TTL_HOURS."],
        ["Approved live", "Customer APIs expose according to subscription access. Tracker exits on price, contract expiry, intraday close/next day, or max holding time."],
        ["Exited", "Exit timestamp/price and P&L are stored; historical approved calls remain queryable."],
        ["Rejected", "Not returned in customer approved-call feeds; retained for administration/history."],
    ], widths=[2300, 7060], font_size=19)

    b += heading("4.2 Live price tracking and exits", 2)
    b += flow("Tracker cycle", [
        "Load calls where status=live and approval_status is pending or approved; include legs/instruments.",
        "Collect exchange/token pairs and request LTP in provider batches.",
        "Update leg current prices and call price_updated_at when a fresh quote is available.",
        "Pending call: keep prices current; reject if pending TTL is exceeded; do not auto-exit while pending.",
        "Approved call: check single-leg target/stop, contract expiry, intraday square-off/next day, or swing max hold.",
        "When an exit condition has usable prices, set exit price/time, status=exited, and calculate/freeze P&L.",
        "Commit updates and report counts/reasons.",
    ])

    b += heading("5. Instrument master synchronization")
    b += flow("Instrument catalog refresh", [
        "Download Angel One instrument master snapshot.",
        "Validate non-empty/plausible snapshot; on failure keep existing catalog and retry later.",
        "Normalize supported cash equity and derivative rows into application fields and segments.",
        "Begin database transaction; mark prior provider instruments inactive.",
        "Batch upsert current snapshot as active; commit atomically.",
        "Call history retains instrument references; missing snapshot rows are inactive, not deleted.",
    ])
    b += para("Instrument APIs provide summary, instrument detail, and call feeds by equity, FO, and commodity. Admin instrument search supports operational lookup.")

    b += heading("6. Saved scanner and algo workflows")
    b += para("Scanner definitions and run snapshots are user-owned. Scanner criteria can constrain active status, segment, exchange, instrument types, symbol text, underlying, option type, price, percent change, and volume. Scanners use Angel One FULL quote snapshots; results are persisted with quote provenance and a completed/partial status.")
    b += flow("6.1 Scanner run", [
        "Authenticated owner creates or selects an active scanner.",
        "Build Instrument query from scanner criteria and candidate limit (default 200).",
        "Request FULL quote snapshots in batches of up to 50 tokens via shared Angel One quote gate.",
        "Apply price, percent-change, and volume filters; skip unavailable/non-positive prices.",
        "Persist ScannerRun results and quote summary; status is partial if some candidate quotes are missing.",
        "Return snapshot; owner may retrieve run history.",
    ])
    b += flow("6.2 Algo run and scheduled execution", [
        "Create algo linked to a scanner owned by the same customer; store config such as direction and quantity.",
        "Activate algo; manual /run checks active state and runs its scanner, or scheduler processes active algos.",
        "Scheduled loop refreshes active scanners once and reuses snapshots for linked algos where possible.",
        "On scanner failure, record failed scanner run and use latest successful/partial snapshot if available.",
        "Map scanner results into AlgoRun signal records with snapshot ID/time, stale flag, direction, quantity, and execution_mode=signal_only.",
        "Persist and expose run history; no broker order is submitted and order_status is not_submitted.",
    ], "If no successful scanner snapshot is available, the scheduler records a failed algo run. Stale snapshots are labeled as stale in both run and signal provenance.")

    b += heading("7. Administrative workflows")
    b += bullets([
        "RA admin call queue: list/filter pending, approved, or rejected calls; inspect, approve, reject, edit, exit, or create calls.",
        "Manual live calls require target and stop on every leg; missing entry prices are filled from live LTP where possible.",
        "Engine controls: read status, run signals by segment (force can bypass market/freshness checks), refresh prices.",
        "Backfill: starts one in-process background task; dry_run defaults true; progress is available at backfill/status. Simulated calls are tagged source=backfill and already exited.",
        "Subscription administration: manage plans, list/grant/update user subscriptions. Admin APIs require RA_ADMIN_API_KEY via X-Admin-Key.",
        "RA audit logging records insert/review actions where configured; optional X-Admin-Name is used as reviewer identity.",
    ])
    b += heading("7.1 Historical backfill notes", 2)
    b += para("Backfill reuses the configured signal rules over historical Angel One candles. It uses a closed bar for the signal and the next bar open for entry to avoid look-ahead. If one bar touches both stop and target, stop is assumed first. Only trades that finish within available data are kept. Default dry_run=true reports prospective inserts without persisting simulated calls.")

    b += heading("8. API surface (current route groups)")
    b += table([
        ["Prefix", "Representative endpoints", "Access"],
        ["/api/v1/auth", "signup, login, refresh, logout, forgot-password, verify-otp, reset-password", "Auth allowlist for signup/login/refresh/password-reset; logout also requires authenticated user"],
        ["/api/v1/users", "GET /me, PATCH /me/profile, DELETE /me", "Bearer user"],
        ["/api/v1/instruments", "summary, equity, fo, commodities, {instrument_id}", "Bearer middleware; segment entitlement gates live calls"],
        ["/api/v1/subscriptions", "plans, checkout, me", "Bearer user"],
        ["/api/v1/scanners", "CRUD, {id}/run, {id}/runs", "Bearer owner; runs require configured Angel One credentials"],
        ["/api/v1/algos", "CRUD, activate, pause, run, runs", "Bearer owner; current outputs are signal-only"],
        ["/api/v1/ra/engine", "status, run-signals, refresh-prices", "Admin key"],
        ["/api/v1/ra/admin", "call review/create/edit/exit, instrument search, backfill", "Admin key"],
        ["/api/v1/ra/admin", "subscription plans and user subscriptions", "Admin key"],
        ["/health", "Basic process health response", "No bearer token"],
    ], widths=[2250, 4140, 2970], font_size=17)
    b += heading("9. Main data entities")
    b += table([
        ["Entity", "Purpose / key relationship"],
        ["User / UserPreference", "Identity and per-user profile/display settings; owner of scanners and algos."],
        ["Instrument", "Provider token, exchange, segment, symbol, contract metadata, active state; referenced by call legs."],
        ["Call / CallLeg", "Research call state, approval status, strategy and rationale; call legs reference instruments and hold prices/action/quantity."],
        ["SubscriptionPlan / UserSubscription", "Segment plan, duration/price and customer entitlement dates/status."],
        ["Scanner / ScannerRun", "Owner criteria and append-only scanner snapshots with quote summaries and results."],
        ["Algo / AlgoRun", "Owner config linked to scanner; signal output snapshots including source provenance and execution status."],
        ["Auth records", "Refresh token/session, password reset OTP/token records as defined in auth model modules."],
    ], widths=[2750, 6610], font_size=19)

    b += heading("10. Deployment and operating model")
    b += flow("Deployment sequence", [
        "Install requirements and configure environment/secrets.",
        "Apply migrations with alembic upgrade head.",
        "Start one persistent service process using run_server.py / Procfile.",
        "FastAPI startup starts in-process loops; monitor /health, app logs, RA logs, and protected engine status.",
        "On shutdown, asyncio loops are cancelled; process restart recreates in-memory status and jobs.",
    ], "The current scheduler is process-local. Keep one app instance/worker to avoid duplicate scheduled provider requests. Multi-replica deployments need a dedicated scheduler or distributed coordination.")
    b += table([
        ["Configuration group", "Examples / controls"],
        ["App / DB", "APP_ENV, DEBUG, API_V1_PREFIX, DATABASE_URL and SQL pool settings"],
        ["Auth / security", "JWT secret, access/refresh lifetime, RA_ADMIN_API_KEY"],
        ["Angel One", "ANGEL_API_KEY, client code, PIN, TOTP secret, quote/candle intervals, timeout"],
        ["RA engine", "RA_ENABLED, RA_AUTO_APPROVE, scan intervals, entry limits, pending TTL, hold days"],
        ["Scanner / subscriptions", "RA_SCANNER_AUTO_REFRESH_ENABLED, refresh interval/candidate cap, SUBSCRIPTIONS_ENFORCED, SUBSCRIPTION_PAYMENT_MODE"],
    ], widths=[2500, 6860], font_size=18)

    b += heading("11. Current implementation boundaries")
    b += bullets([
        "Subscription provider checkout, payment confirmation, and signed payment webhook are not implemented; provider mode leaves subscriptions pending.",
        "Algo is signal generation/provenance only; there is no broker order placement in the current AlgoService.",
        "Market sessions use weekday/fixed-time rules in IST and do not model exchange holidays.",
        "Scheduler, backfill progress, and engine last-run state are in memory and reset on process restart.",
        "Auth middleware currently protects all /api/v1 paths except the explicit auth allowlist; instrument reads are not anonymous even if route-level optional dependencies exist.",
        "The deployment must use one scheduler-owning application instance unless job execution is moved or coordinated externally.",
    ])
    b += heading("12. Code map and source of truth")
    b += table([
        ["Concern", "Primary source paths"],
        ["App, middleware, startup", "app/main.py; app/api/v1/router.py; run_server.py"],
        ["Auth and user", "app/modules/auth; app/modules/users"],
        ["Instruments and calls", "app/modules/ra/instruments"],
        ["RA signal, tracker, scheduling, admin", "app/modules/ra/engine"],
        ["Subscriptions", "app/modules/subscriptions"],
        ["Saved scanners and algos", "app/modules/scanner; app/modules/algo"],
        ["DB models/session/migrations", "app/db; migrations/versions"],
        ["Existing longer technical guide", "TECHNICAL_DOCUMENTATION.md; DEPLOYMENT.md"],
    ], widths=[3000, 6360], font_size=19)
    b += para("End of document • Describes repository behavior inspected on 14 December 2026.", size=17, color="566579", align="center", before=250, after=0)
    return b


def make_docx():
    body = build_body()
    sect = el("w:sectPr", {},
        el("w:pgSz", {"w:w": 12240, "w:h": 15840}) +
        el("w:pgMar", {"w:top": 850, "w:right": 1440, "w:bottom": 850, "w:left": 1440, "w:header": 450, "w:footer": 450, "w:gutter": 0}) +
        el("w:cols", {"w:space": 720}) + el("w:docGrid", {"w:linePitch": 360})
    )
    document = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="{W}" xmlns:r="{R}" xmlns:xml="{XML}"><w:body>{body}{sect}</w:body></w:document>'
    styles = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="{W}">
<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Aptos" w:hAnsi="Aptos"/><w:sz w:val="21"/><w:color w:val="243247"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="280" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:rPr><w:rFonts w:ascii="Aptos" w:hAnsi="Aptos"/><w:sz w:val="21"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:qFormat/><w:pPr><w:keepNext/><w:outlineLvl w:val="0"/></w:pPr><w:rPr><w:b/><w:color w:val="17365D"/><w:sz w:val="32"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:basedOn w:val="Normal"/><w:qFormat/><w:pPr><w:keepNext/><w:outlineLvl w:val="1"/></w:pPr><w:rPr><w:b/><w:color w:val="17365D"/><w:sz w:val="25"/></w:rPr></w:style>
</w:styles>'''
    content_types = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/><Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/><Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/><Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/></Types>'''
    root_rels = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/><Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/></Relationships>'''
    doc_rels = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rIdStyles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>'''
    core = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><dc:title>Backend Application Overview</dc:title><dc:subject>Current architecture, DFD, flows, and workflows</dc:subject><dc:creator>Backend Engineering</dc:creator><cp:keywords>backend, DFD, workflow, FastAPI</cp:keywords></cp:coreProperties>'''
    app = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes"><Application>Microsoft Word</Application></Properties>'''
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(OUT, "w", ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", root_rels)
        z.writestr("word/document.xml", document)
        z.writestr("word/styles.xml", styles)
        z.writestr("word/_rels/document.xml.rels", doc_rels)
        z.writestr("docProps/core.xml", core)
        z.writestr("docProps/app.xml", app)
    print(OUT.resolve())


if __name__ == "__main__":
    make_docx()
