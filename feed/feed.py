#!/usr/bin/env python3
"""alarm-city feed: a small local MCP server (stdio) that reads live state for the Alarm city map.

Read-only by construction: it runs only `aws ... describe-* / list-* / get-queue-attributes` with the
profile named in config.json, and plain GETs of the two site URLs. It writes nothing anywhere.

  python3 feed.py             MCP server on stdin/stdout (what the Claude app starts)
  python3 feed.py web [port]  the same answers over HTTP on 127.0.0.1, plus the page itself (needs FEED_TOKEN)
  python3 feed.py snapshot    print the snapshot once (alarms, history, services, queues)
  python3 feed.py screens     print the site checks once (images shortened)
  python3 feed.py selftest    check the classification and parsing rules
"""
import base64, hmac, json, os, pathlib, re, shutil, subprocess, sys, tempfile, threading, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

HERE = pathlib.Path(__file__).resolve().parent
CFG = {"profile": "default", "region": "eu-west-1", "aws": shutil.which("aws") or "/opt/homebrew/bin/aws",
       "chrome": "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
       "pager_topic_hint": "opsgenie", "screens": {"app": "", "portal": ""},
       "gc": "/opt/homebrew/bin/gc", "city": "", "rigs": [],
       # your own naming: prefixes cut off alarm names before grouping ("acme-api-"), and words that mark an alarm as a service's
       "name_prefixes": [], "service_words": [], "service_alarms": {},
       # web mode without the pictures beside it (a text-only Lambda zip): the address the sprites folder is published at
       "sprites": ""}
if (HERE / "config.json").exists():
    CFG.update(json.loads((HERE / "config.json").read_text()))


def from_env():
    """Settings the host passes as FEED_PROFILE, FEED_REGION, FEED_NAME, FEED_PAGER_TOPIC_HINT, FEED_CITY, FEED_SPRITES,
    FEED_NAME_PREFIXES and FEED_SERVICE_WORDS win over config.json.
    An empty FEED_PROFILE means: no profile, use the role this code runs as. Inside a Lambda that is the default."""
    if os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        CFG["profile"] = ""
    for k in ("profile", "region", "name", "pager_topic_hint", "city", "sprites"):
        if os.environ.get("FEED_" + k.upper()) is not None:
            CFG[k] = os.environ["FEED_" + k.upper()]
    for k in ("name_prefixes", "service_words"):   # lists: comma-separated
        if os.environ.get("FEED_" + k.upper()) is not None:
            CFG[k] = [x for x in os.environ["FEED_" + k.upper()].split(",") if x]


from_env()


class FeedError(Exception):
    pass


def aws(service, op, region=None, max_items=None, **params):
    """One read-only AWS call, every page of it. `params` are the API's own names, so the same call works both ways:
    with a profile through the aws command (a signed-in Mac), without one through the SDK (a Lambda running as its role)."""
    if not CFG["profile"]:
        return sdk(service, op, region or CFG["region"], max_items, params)
    cmd = [CFG["aws"], service, op, "--profile", CFG["profile"], "--region", region or CFG["region"], "--output", "json"]
    if params:
        cmd += ["--cli-input-json", json.dumps(params)]
    if max_items:
        cmd += ["--max-items", str(max_items)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
    except subprocess.TimeoutExpired:
        raise FeedError("AWS did not answer within 45 s (%s %s)" % (service, op))
    if r.returncode:
        raise FeedError(explain(r.stderr or "", (service, op)))
    return json.loads(r.stdout or "{}")


_clients = {}


def sdk(service, op, region, max_items, params):
    import boto3                      # in every Lambda Python runtime; not needed on a Mac that uses a profile
    from botocore.exceptions import BotoCoreError, ClientError
    op = op.replace("-", "_")
    try:
        with _lock:                   # making a client is not thread-safe; using one is
            c = _clients.get((service, region)) or _clients.setdefault((service, region), boto3.client(service, region_name=region))
        if c.can_paginate(op):
            return c.get_paginator(op).paginate(PaginationConfig={"MaxItems": max_items}, **params).build_full_result()
        return getattr(c, op)(**params)
    except (BotoCoreError, ClientError) as e:
        raise FeedError(explain(str(e), (service, op)))


def login_profile():
    """The profile that holds the sign-in: a role profile borrows its source profile's."""
    p = CFG["profile"]
    try:
        for _ in range(4):
            src = subprocess.run([CFG["aws"], "configure", "get", "source_profile", "--profile", p],
                                 capture_output=True, text=True, timeout=10).stdout.strip()
            if not src:
                break
            p = src
    except (OSError, subprocess.TimeoutExpired):
        pass
    return p


def explain(stderr, args):
    """One plain sentence for a failed aws call. A refused action is checked first: its message names an SSO role too."""
    denied = re.search(r"not authorized to perform: (\S+)", stderr)
    if denied or "AccessDenied" in stderr:
        who = "profile " + CFG["profile"] if CFG["profile"] else "role this feed runs as"
        return "The AWS %s is not allowed to %s." % (who, denied.group(1) if denied else " ".join(args[:2]))
    if CFG["profile"] and ("SSO session" in stderr or "sso login" in stderr or "Token has expired" in stderr):
        return "AWS sign-in expired. On this Mac run: aws sso login --profile " + login_profile()
    return "%s: %s" % (" ".join(args[:2]), (stderr.strip().splitlines()[-1:] or ["unknown error"])[0][:160])


def ms(v):
    """AWS timestamp (ISO string, epoch seconds, or the SDK's datetime) -> epoch milliseconds."""
    if isinstance(v, (int, float)):
        return int(v * 1000)
    if isinstance(v, datetime):
        return int(v.timestamp() * 1000)
    return int(datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp() * 1000)


def namespace(a):
    if a.get("Namespace"):
        return a["Namespace"]
    for m in a.get("Metrics", []):
        ns = m.get("MetricStat", {}).get("Metric", {}).get("Namespace")
        if ns:
            return ns
    return ""


def area(name, ns):
    """Which district an alarm lives in. First match wins."""
    n, w = name.lower(), parts(name)   # short words count only as words: "rewards" is not rds, "chatroom" is not oom
    if "schedul" in n or ns in ("AWS/Events", "AWS/Scheduler"):
        return "sched"
    if ns == "AWS/SQS" or "queue" in n or "deadletter" in n:
        return "queue"
    if ns in ("AWS/ApplicationELB", "AWS/ELB", "AWS/CloudFront", "AWS/WAFV2"):
        return "gate"
    if ns in ("AWS/ECS", "ECS/ContainerInsights") or any(k in n for k in ("cpu", "memory", "task", *CFG["service_words"])) or any(x.startswith("oom") for x in w):
        return "ecs"
    if ns in ("AWS/RDS", "AWS/ES", "AWS/OpenSearchService", "AWS/ElastiCache") or any(k in n for k in ("elasticsearch", "valkey", "redis")) \
            or any(x.startswith(("db", "rds")) or x.endswith("db") for x in w):
        return "data"
    if any(k in n for k in ("5xx", "latency", "unhealthy")):
        return "gate"
    return "shop"


ENV = r"(?:production|staging|dev)"


def place(name, ns):
    """(district, building) for an alarm. Alarms about the same service or job share one building."""
    m = re.match(r"^Log archive: (?:/ecs/|cwl-archive-)?(\S+)", name)
    if m:  # about log delivery, not the service or job the logs come from; a log group's alarms share one building
        return "shop", "Log archive: " + m.group(1)
    m = re.match(r"^%s-(.+)-(?:unhealthy-hosts|target-5xx|latency-p99|elb-5xx)$" % ENV, name)
    if m:  # the per-service load-balancer set is that service's health, so it stands with the services
        return "ecs", m.group(1)
    m = re.search(r"scheduled-lambda-(?:errors|not-invoked)-(.+)$", name)
    if m:
        return "shop", m.group(1)
    m = re.search(r"-(?:dead-letters|queue-stalled)-(.+)$", name)
    if m:
        return "queue", m.group(1)
    m = re.search(r"scheduled-task-no-success-(.+)$", name)
    if m:
        return "sched", m.group(1)
    a = area(name, ns)
    if a == "sched":
        return a, "scheduler"
    prefixes = "|".join(re.escape(x) for x in sorted(CFG["name_prefixes"], key=len, reverse=True))   # longest first
    m = re.match(r"^(?:%s)?(?:%s-)?(.+?)-(?:backlog-stuck|queue-depth|cpu-burst|oom|heartbeat-missing|task-stopped|task-failed)$" % (prefixes, ENV), name)
    return a, (m.group(1) if m else name)


def action_kind(arn):
    fields = arn.split(":", 5)
    if len(fields) != 6:
        return "Other action"
    service, resource = fields[2], fields[5]
    if service == "automate" and fields[4] == "ec2":
        return {"reboot": "Reboots EC2", "recover": "Recovers EC2", "stop": "Stops EC2",
                "terminate": "Terminates EC2"}.get(resource, "EC2 action")
    return {"lambda": "Invokes Lambda", "ssm": "Creates an OpsItem", "ssm-incidents": "Starts an incident",
            "sns": "Publishes to SNS", "autoscaling": "Runs a scaling policy"}.get(service, "Other action")


def action_labels(a):
    if not a.get("ActionsEnabled", True):
        return ["Actions disabled"]
    return sorted({action_kind(arn) for arn in a.get("AlarmActions", [])})


def route(a):
    """Keep the four panel colours. The card lists the configured actions separately."""
    acts = a.get("AlarmActions", []) if a.get("ActionsEnabled", True) else []
    if acts and all(scaling_action(x) for x in acts):
        return "scale"
    other = [x for x in acts if not scaling_action(x) and ":automate:" not in x]
    hint = CFG["pager_topic_hint"].lower()
    if any(":ssm-incidents:" in x or (":sns:" in x and hint and hint in x.rsplit(":", 1)[-1].lower()) for x in other):
        return "pager"
    return "chat" if other else "silent"


def scaling_action(action):
    if ":sns:" in action:
        return any(w.startswith(("scal", "autoscal")) for w in parts(action.rsplit(":", 1)[-1]))
    return ":autoscaling:" in action


def transition(summary):
    m = re.search(r"from (\w+) to (\w+)", summary or "")
    return (m.group(1), m.group(2)) if m else None


def made_by_autoscaling(name):
    return name.startswith("TargetTracking-")


def dimension_values(a):
    dims = list(a.get("Dimensions", []))
    for m in a.get("Metrics", []):
        dims += m.get("MetricStat", {}).get("Metric", {}).get("Dimensions", [])
    return {(d["Name"], d["Value"]) for d in dims}


def words(name):
    return set(re.split(r"[^a-z0-9]+", name.lower())) - {""}


def parts(name):
    """The words of a name, also split where capitals mark them: "HighCPUUtilization" gives high, cpu, utilization."""
    return words(re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "-", name))


def mark_watched(alarms, services, queues):
    """Say which services and queues no alarm watches. An alarm that only drives autoscaling tells nobody, so it does not count."""
    watching = [a for a in alarms if a["route"] != "scale"]
    dimensions = {pair for a in watching for pair in a["watch"]}
    alarm_names = {a["name"] for a in watching}
    service_alarms = CFG.get("service_alarms", {})
    for q in queues:
        q["watched"] = ("QueueName", q["name"]) in dimensions
    for s in services:
        direct = ("ServiceName", s["name"]) in dimensions
        target = any(("TargetGroup", t) in dimensions for t in s["tgs"])
        indirect = any(name in alarm_names for name in service_alarms.get(s["name"], []))
        s["watched"] = direct or target or indirect


ALARM_TYPES = ["MetricAlarm", "CompositeAlarm"]


def alarms():
    d = aws("cloudwatch", "describe-alarms", AlarmTypes=ALARM_TYPES)
    out, hidden = [], 0
    for a in d.get("MetricAlarms", []) + d.get("CompositeAlarms", []):
        if made_by_autoscaling(a["AlarmName"]):
            hidden += 1
            continue
        district, building = place(a["AlarmName"], namespace(a))
        out.append({"name": a["AlarmName"], "area": district, "group": building, "route": route(a), "state": a["StateValue"],
                    "actions": action_labels(a),
                    "since": ms(a["StateUpdatedTimestamp"]), "reason": (a.get("StateReason") or "")[:160], "watch": dimension_values(a)})
    return {"alarms": sorted(out, key=lambda x: x["name"].lower()), "hidden": hidden}


def history():
    start = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    d = aws("cloudwatch", "describe-alarm-history", max_items=1500,
            AlarmTypes=ALARM_TYPES, HistoryItemType="StateUpdate", StartDate=start)
    out = []
    for h in d.get("AlarmHistoryItems", []):
        tr = transition(h.get("HistorySummary"))
        if tr and not made_by_autoscaling(h["AlarmName"]):
            out.append({"name": h["AlarmName"], "t": ms(h["Timestamp"]), "from": tr[0], "to": tr[1]})
    return {"history": sorted(out, key=lambda x: x["t"]), "historyCut": bool(d.get("NextToken"))}


def services():
    out = []
    for cluster in aws("ecs", "list-clusters").get("clusterArns", []):
        arns = aws("ecs", "list-services", cluster=cluster).get("serviceArns", [])
        for i in range(0, len(arns), 10):
            for s in aws("ecs", "describe-services", cluster=cluster, services=arns[i:i + 10]).get("services", []):
                deps = s.get("deployments", [])
                primary = [x for x in deps if x.get("status") == "PRIMARY"] or deps
                out.append({"name": s["serviceName"], "running": s.get("runningCount", 0), "desired": s.get("desiredCount", 0),
                            "deploying": len(deps) > 1 or any(x.get("rolloutState") == "IN_PROGRESS" for x in deps),
                            "deployedAt": ms(primary[0]["createdAt"]) if primary else 0,
                            "tgs": [lb["targetGroupArn"].split(":")[-1] for lb in s.get("loadBalancers", []) if lb.get("targetGroupArn")]})
    return {"services": sorted(out, key=lambda x: x["name"])}


def is_dead_letter(name):
    return bool(re.search(r"dlq|dead.?letter|[-_]dead(\.fifo)?$", name, re.I))


def queues():
    urls = aws("sqs", "list-queues").get("QueueUrls", [])

    def one(u):
        at = aws("sqs", "get-queue-attributes", QueueUrl=u,
                 AttributeNames=["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"]).get("Attributes", {})
        name = u.rsplit("/", 1)[-1]
        # a dead-letter queue holds failures, not work in progress, so the map counts it apart from traffic
        return {"name": name, "dead": is_dead_letter(name), "visible": int(at.get("ApproximateNumberOfMessages", 0)),
                "inflight": int(at.get("ApproximateNumberOfMessagesNotVisible", 0))}
    with ThreadPoolExecutor(8) as ex:
        reads = [ex.submit(one, url) for url in urls]
        rows, failures = [], []
        for read in reads:
            try:
                rows.append(read.result())
            except FeedError as e:
                failures.append(str(e))
    result = {"queues": sorted(rows, key=lambda x: x["name"])}
    if failures:
        result["queuesSkipped"] = len(failures)
        result["queueError"] = "%d of %d queues read. %s" % (len(rows), len(urls), failures[0])
    return result


def waf():
    """Requests the web firewalls blocked in the last 15 minutes, in total and per rule: the monsters at the map's walls.
    CloudFront firewalls report in us-east-1, regional ones in the home region."""
    end = datetime.now(timezone.utc)
    span = [(end - timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M:%SZ"), end.strftime("%Y-%m-%dT%H:%M:%SZ")]
    jobs = []
    for region in sorted({"us-east-1", CFG["region"]}):
        for m in aws("cloudwatch", "list-metrics", region=region, Namespace="AWS/WAFV2", MetricName="BlockedRequests").get("Metrics", []):
            dims = {d["Name"]: d["Value"] for d in m["Dimensions"]}
            if set(dims) - {"Region"} == {"WebACL", "Rule"}:   # per-rule totals only, not the per-country or per-label splits
                jobs.append((region, m["Dimensions"], dims))

    def one(job):
        region, dimensions, dims = job
        d = aws("cloudwatch", "get-metric-statistics", region=region, Namespace="AWS/WAFV2", MetricName="BlockedRequests",
                Dimensions=dimensions, StartTime=span[0], EndTime=span[1], Period=900, Statistics=["Sum"])
        return {"acl": dims["WebACL"], "rule": dims["Rule"], "blocked": int(sum(p["Sum"] for p in d.get("Datapoints", [])))}
    with ThreadPoolExecutor(8) as ex:
        rows = list(ex.map(one, jobs))
    return {"waf": waf_summary(rows)}


def waf_summary(rows):
    """The "ALL" rule is each firewall's own total; the named rules say what kind of traffic it was."""
    rules = sorted((r for r in rows if r["rule"] != "ALL" and r["blocked"]), key=lambda r: -r["blocked"])
    return {"blocked": sum(r["blocked"] for r in rows if r["rule"] == "ALL"), "minutes": 15,
            "rules": [{"rule": r["rule"], "blocked": r["blocked"]} for r in rules[:4]]}


def beads():
    """Every open bead in the agent city (its own tracker plus each rig's)."""
    env = dict(os.environ, PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin")   # the Claude app starts the feed with a bare PATH
    out = []
    for rig in [None] + list(CFG["rigs"]):
        cmd = [CFG["gc"], "bd"] + (["--rig", rig] if rig else []) + ["list", "--limit", "0", "--json"]
        try:
            r = subprocess.run(cmd, cwd=CFG["city"], capture_output=True, text=True, timeout=40, env=env)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise FeedError("agent city did not answer: %s" % str(e)[:100])
        if r.returncode:
            raise FeedError("agent city: %s" % ((r.stderr or "").strip().splitlines()[-1:] or ["bd list failed"])[0][:160])
        out += json.loads(r.stdout or "[]")
    return {"beads": out}


def crews(bead_list, alarm_names):
    """Beads that are about an alarm or a Sentry issue: who, if anyone, is on each fire.
    A bead belongs to an alarm by an `alarm=<name>` label or by naming the alarm in its title; to a Sentry issue by `sentry=<id>`."""
    out = []
    for b in bead_list:
        labels = dict(l.split("=", 1) for l in b.get("labels") or [] if "=" in l)
        title = b.get("title") or ""
        alarm = labels.get("alarm") or next((n for n in alarm_names if len(n) >= 8 and n.lower() in title.lower()), None)
        if alarm or labels.get("sentry"):
            out.append({"id": b["id"], "title": title[:100], "status": b.get("status"), "agent": b.get("assignee"),
                        "alarm": alarm, "sentry": labels.get("sentry")})
    return out


_cache, _lock = {}, threading.Lock()


_cfg_seen = None


def reload_config():
    """Pick up edits to config.json without restarting the app that runs this feed (it starts the feed once and keeps it)."""
    global _cfg_seen
    f = HERE / "config.json"
    seen = f.stat().st_mtime if f.exists() else None
    if seen != _cfg_seen:
        try:
            settings = json.loads(f.read_text()) if seen else {}
            CFG["service_alarms"] = settings.get("service_alarms", {})
            CFG.update(settings)
            from_env()
        except ValueError:
            return            # half-saved file: keep the old settings and look again next time
        _cfg_seen = seen
        with _lock:
            _cache.clear()    # answers made with the old settings are stale


def cached(key, ttl, fn):
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
    val = fn()
    with _lock:
        _cache[key] = (time.time(), val)
    return val


def snapshot():
    """Everything the map needs from AWS. A section that fails is left out and named in `errors`; the rest still arrives."""
    reload_config()
    parts = [("alarms", 45, alarms), ("history", 300, history), ("services", 45, services), ("queues", 45, queues), ("waf", 120, waf)]
    if CFG["city"]:
        parts.append(("beads", 60, beads))
    out, errors = {"at": int(time.time() * 1000), "source": CFG.get("name") or CFG["profile"], "region": CFG["region"]}, []
    with ThreadPoolExecutor(4) as ex:
        futs = [(k, ex.submit(cached, k, ttl, fn)) for k, ttl, fn in parts]
        for k, f in futs:
            try:
                out.update(f.result())
            except FeedError as e:
                if str(e) not in errors:
                    errors.append(str(e))
            except Exception as e:  # a parsing surprise in one section must not take the others down
                errors.append("%s: %s" % (k, str(e)[:120]))
    if "queueError" in out:
        errors.append(out.pop("queueError"))
    if "beads" in out:
        out["crews"] = crews(out.pop("beads"), [a["name"] for a in out.get("alarms", [])])
    if "alarms" in out:   # without the alarm list nothing can be called unwatched
        for key in ("services", "queues"):
            if key in out:
                out[key] = [row.copy() for row in out[key]]
        mark_watched(out["alarms"], out.get("services", []), out.get("queues", []))
        # the cached sections are shared between calls, so the helper fields are dropped from copies
        out["alarms"] = [{k: v for k, v in a.items() if k != "watch"} for a in out["alarms"]]
    if "services" in out:
        out["services"] = [{k: v for k, v in x.items() if k != "tgs"} for x in out["services"]]
    out["errors"] = errors
    return out


def ping(url):
    t0 = time.time()
    req = urllib.request.Request(url, headers={"User-Agent": "alarm-city-feed/1"})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            status, err = r.status, None
    except urllib.error.HTTPError as e:
        status, err = e.code, "HTTP %d %s" % (e.code, e.reason)
    except Exception as e:
        status, err = 0, str(getattr(e, "reason", e))[:120] or "no answer"
    return {"status": status, "ms": int((time.time() - t0) * 1000), "up": 0 < status < 500, "error": err if not 0 < status < 500 else None}


def shot(url):
    """Homepage screenshot as a small JPEG data URL, or None. Uses headless Chrome and macOS sips; no extra packages."""
    with tempfile.TemporaryDirectory() as d:
        png, jpg = d + "/s.png", d + "/s.jpg"
        try:
            subprocess.run([CFG["chrome"], "--headless=new", "--disable-gpu", "--hide-scrollbars", "--window-size=1280,800",
                            "--virtual-time-budget=6000", "--timeout=20000", "--no-first-run", "--disable-background-networking",
                            "--disable-component-update", "--disable-extensions", "--user-data-dir=" + d + "/profile", "--screenshot=" + png, url],
                           capture_output=True, timeout=90)   # a heavy page (a forum) takes over 30 s in headless Chrome
            subprocess.run(["/usr/bin/sips", "-Z", "480", "-s", "format", "jpeg", "-s", "formatOptions", "60", png, "--out", jpg],
                           capture_output=True, timeout=20)
            return "data:image/jpeg;base64," + base64.b64encode(pathlib.Path(jpg).read_bytes()).decode()
        except Exception:
            return None


_shots, _shot_lock = {}, threading.Lock()   # url -> (taken at, image, being retaken)


def shot_later(url):
    """The newest screenshot we have, maybe None. A missing or 10-minute-old one is retaken in the background,
    one Chrome at a time (two at once stall each other), so a slow page never holds up the answer."""
    at, img, busy = _shots.get(url, (0, None, False))
    if not busy and time.time() - at > 600:
        _shots[url] = (at, img, True)

        def work():
            with _shot_lock:
                new = shot(url)
            _shots[url] = (time.time(), new or img, False)   # a failed retake keeps the old picture
        threading.Thread(target=work, daemon=True).start()
    return img


def screens():
    reload_config()
    out = []
    # "screens_for" in config.json gives a profile its own site addresses, so the screens follow the environment shown
    for key, url in CFG.get("screens_for", {}).get(CFG["profile"], CFG["screens"]).items():
        if not re.match(r"https://", url or ""):
            out.append({"key": key, "configured": False})
            continue
        p = cached("ping:" + url, 20, lambda: ping(url))
        row = {"key": key, "configured": True, "checked": int(time.time() * 1000)}
        row.update(p)
        # while the site is up the map shows its picture; when it is down it shows the error instead
        row["image"] = shot_later(url) if p["up"] else None
        out.append(row)
    return {"at": int(time.time() * 1000), "screens": out}


TOOLS = {
    "snapshot": (snapshot, "Alarm states, 7 days of state changes, ECS services and queue depths (read-only)."),
    "screens": (screens, "Reachability and a small screenshot of the configured site homepages (read-only)."),
}


def serve():
    def send(obj):
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
        if mid is None:          # a notification: nothing to answer
            continue
        if method == "initialize":
            res = {"protocolVersion": params.get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {}},
                   "serverInfo": {"name": "alarm-city", "version": "1"}}
        elif method == "ping":
            res = {}
        elif method == "tools/list":
            res = {"tools": [{"name": n, "description": d, "inputSchema": {"type": "object", "properties": {}},
                              "annotations": {"readOnlyHint": True, "destructiveHint": False}} for n, (_, d) in TOOLS.items()]}
        elif method == "tools/call" and params.get("name") in TOOLS:
            try:
                data = TOOLS[params["name"]][0]()
                res = {"content": [{"type": "text", "text": json.dumps(data)}], "structuredContent": data, "isError": False}
            except Exception as e:
                res = {"content": [{"type": "text", "text": str(e)[:300]}], "isError": True}
        else:
            send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "unknown method or tool"}})
            continue
        send({"jsonrpc": "2.0", "id": mid, "result": res})


TOKEN_FILE = HERE / ".token"   # written by install.sh; FEED_TOKEN wins
ROOT = HERE if (HERE / "index.html").exists() else HERE.parent   # the page and its sprites: beside the feed in a Lambda zip, one up in the repo


def web(method, path, auth):
    """One request of the web mode -> (status, content type, bytes). The page and its sprites are public: they hold no data.
    Every answer from AWS needs the token."""
    if method != "GET":
        return 405, "text/plain", b"GET only"
    if path in ("/", "/index.html") and (ROOT / "index.html").exists():
        return 200, "text/html; charset=utf-8", (ROOT / "index.html").read_bytes()
    if re.fullmatch(r"/sprites/[a-z0-9-]+\.webp", path):   # the pattern keeps the path inside sprites/
        if (ROOT / path[1:]).exists():
            return 200, "image/webp", (ROOT / path[1:]).read_bytes()
        if CFG["sprites"]:   # not in this zip: send the browser to where the pictures are published
            return 302, "text/plain", (CFG["sprites"].rstrip("/") + path[len("/sprites"):]).encode()
        return 404, "text/plain", b"not found"
    tool = TOOLS.get(path.strip("/"))
    if not tool:
        return 404, "text/plain", b"not found"
    token = os.environ.get("FEED_TOKEN") or (TOKEN_FILE.read_text().strip() if TOKEN_FILE.exists() else "")
    if len(token) < 20:   # never serve data unguarded because a setting was forgotten
        return 503, "text/plain", b"No access token is set (FEED_TOKEN or feed/.token, 20 characters or more), so no data is served"
    if not hmac.compare_digest(auth.encode(), ("Bearer " + token).encode()):
        return 401, "text/plain", b"token needed"
    try:
        return 200, "application/json", json.dumps(tool[0]()).encode()
    except Exception as e:
        return 500, "text/plain", str(e)[:300].encode()


def web_headers(status, ctype, body):
    h = {"Content-Type": ctype, "Cache-Control": "max-age=86400" if ctype == "image/webp" or status == 302 else "no-store", "X-Content-Type-Options": "nosniff"}
    if status == 302:
        h["Location"] = body.decode()
    return h


def serve_web(port):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            status, ctype, body = web(self.command, self.path.split("?")[0], self.headers.get("Authorization", ""))
            self.send_response(status)
            for k, v in web_headers(status, ctype, body).items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        do_POST = do_PUT = do_DELETE = do_GET

        def log_message(self, *a):
            pass
    print("Open http://127.0.0.1:%d/ and paste the access token when the page asks (%s)." %
          (port, "from FEED_TOKEN" if os.environ.get("FEED_TOKEN") else "it is in feed/.token"), flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()   # this Mac only; a Lambda function URL is the way to share it


def handler(event, context):
    """AWS Lambda behind a function URL: handler name `feed.handler`, zip = feed.py + index.html + sprites/."""
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    method = ((event.get("requestContext") or {}).get("http") or {}).get("method", "GET")
    status, ctype, body = web(method, event.get("rawPath", "/"), headers.get("authorization", ""))
    return {"statusCode": status, "headers": web_headers(status, ctype, body), "body": base64.b64encode(body).decode(), "isBase64Encoded": True}


def selftest_history():
    from unittest.mock import patch

    items = [{"AlarmName": "combined", "AlarmType": "CompositeAlarm", "Timestamp": 2,
              "HistorySummary": "Alarm updated from OK to ALARM"},
             {"AlarmName": "cpu", "AlarmType": "MetricAlarm", "Timestamp": 1,
              "HistorySummary": "Alarm updated from ALARM to OK"}]
    with patch(__name__ + ".aws", return_value={"AlarmHistoryItems": items}) as read:
        result = history()
    assert read.call_args.kwargs["AlarmTypes"] == ["MetricAlarm", "CompositeAlarm"]
    assert result["history"] == [{"name": "cpu", "t": 1000, "from": "ALARM", "to": "OK"},
                                 {"name": "combined", "t": 2000, "from": "OK", "to": "ALARM"}]


def selftest():
    kept_names = {k: CFG[k] for k in ("name_prefixes", "service_words", "service_alarms")}
    CFG.update(name_prefixes=["acme-api-", "acme-", "ac-"], service_words=["gateway"], service_alarms={})
    try:
        selftest_rules()
        selftest_history()
    finally:
        CFG.update(kept_names)
    print("selftest ok")


def selftest_rules():
    cases = [("acme-api-production-web-cpu-burst", "AWS/ECS", "ecs"), ("Gateway core 5xx", "AWS/ApplicationELB", "gate"), ("staging-gateway-elb-5xx", "AWS/ApplicationELB", "gate"),
             ("acme-api-production-sqs-high-worker-oom", "", "ecs"), ("acme-api-production-sqs-worker-queue-depth", "AWS/SQS", "queue"),
             ("Acme_HighQueue_DeadLetter_Messages", "AWS/SQS", "queue"), ("acme-api-production-scheduler-oom", "", "sched"),
             ("acme-production-scheduled-lambda-errors-x", "AWS/Lambda", "sched"), ("Acme_api_db_high_load", "AWS/RDS", "data"),
             ("Acme_ElasticSearch_ClusterStatus_Red", "AWS/ES", "data"), ("production-api-target-5xx", "AWS/ApplicationELB", "gate"),
             ("Log archive: x not delivering to S3", "AWS/Logs", "shop"),
             ("rewards-lambda-errors", "AWS/Lambda", "shop"), ("feedback-lambda-errors", "AWS/Lambda", "shop"), ("sandbox-lambda-errors", "AWS/Lambda", "shop"),
             ("chatroom-lambda-errors", "AWS/Lambda", "shop"), ("ApiDbConnectionsHigh", "", "data"), ("prod-mongodb-lag", "", "data"), ("MyRDSInstanceStorage", "", "data"),
             ("OOMKilled-web", "", "ecs"), ("HighCPUUtilization", "", "ecs")]
    for name, ns, want in cases:
        assert area(name, ns) == want, (name, area(name, ns), want)
    for name, ns, want in [("staging-api-target-5xx", "AWS/ApplicationELB", ("ecs", "api")), ("staging-login-admin-unhealthy-hosts", "AWS/ApplicationELB", ("ecs", "login-admin")),
                           ("acme-api-staging-scheduled-task-no-success-invoice-run", "", ("sched", "invoice-run")), ("acme-api-staging-scheduler-oom", "", ("sched", "scheduler")),
                           ("acme-api-staging-scheduled-task-failed", "", ("sched", "scheduler")), ("acme-staging-scheduled-lambda-not-invoked-report-builder-cron", "AWS/Lambda", ("shop", "report-builder-cron")),
                           ("acme-staging-scheduled-lambda-errors-report-builder-cron", "AWS/Lambda", ("shop", "report-builder-cron")), ("acme-api-staging-sqs-high-worker-queue-depth", "AWS/SQS", ("queue", "sqs-high-worker")),
                           ("acme-api-staging-sqs-high-worker-backlog-stuck", "AWS/SQS", ("queue", "sqs-high-worker")), ("acme-api-production-web-cpu-burst", "AWS/ECS", ("ecs", "web")),
                           ("Gateway core 5xx", "AWS/ApplicationELB", ("gate", "Gateway core 5xx")), ("acme-staging-content-rds-scaling", "AWS/RDS", ("data", "acme-staging-content-rds-scaling"))]:
        assert place(name, ns) == want, (name, place(name, ns), want)
    sns = "arn:aws:sns:eu-west-1:1:"
    assert route({"AlarmActions": [sns + "OpsGenie-prod"]}) == "pager"
    assert route({"AlarmActions": [sns + "ops-alerts"]}) == "chat"
    assert route({"AlarmActions": [sns + "Content-RDS-Serverless-scale"]}) == "scale" and route({"AlarmActions": [sns + "x-zero-scaledown", sns + "ops-alerts"]}) == "chat"
    assert route({"AlarmActions": ["arn:aws:autoscaling:eu-west-1:1:scalingPolicy:x"]}) == "scale"
    assert route({"AlarmActions": [sns + "prod-escalation"]}) == "chat" and route({"AlarmActions": [sns + "AppAutoScaling"]}) == "scale"
    assert route({"AlarmActions": ["arn:aws:ssm-incidents::1:response-plan/x"]}) == "pager"
    reboot = "arn:aws:automate:eu-west-1:ec2:reboot"
    function = "arn:aws:lambda:eu-west-1:1:function:archive"
    assert route({"AlarmActions": [reboot]}) == "silent"
    assert route({"AlarmActions": [reboot, function]}) == "chat"
    assert action_labels({"AlarmActions": [reboot, function]}) == ["Invokes Lambda", "Reboots EC2"]
    assert action_labels({"AlarmActions": [function], "ActionsEnabled": False}) == ["Actions disabled"]
    assert action_kind(sns + "alerts") == "Publishes to SNS"
    assert route({"AlarmActions": ["arn:aws:autoscaling:eu-west-1:1:scalingPolicy:x", "arn:aws:lambda:eu-west-1:1:function:notify"]}) == "chat"
    assert route({"AlarmActions": []}) == "silent" and route({"AlarmActions": [sns + "x"], "ActionsEnabled": False}) == "silent"
    assert transition("Alarm updated from OK to ALARM") == ("OK", "ALARM") and transition("x") is None
    assert ms("2026-12-11T19:34:15.123000+00:00") == 1797017655123 and ms(1.5) == 1500
    assert namespace({"Metrics": [{"Expression": "a/b"}, {"MetricStat": {"Metric": {"Namespace": "AWS/SQS"}}}]}) == "AWS/SQS"
    from unittest.mock import patch

    def read_queue(service, op, **params):
        if op == "list-queues":
            return {"QueueUrls": ["sqs/main", "sqs/denied"]}
        if params["QueueUrl"] == "sqs/denied":
            raise FeedError("access denied")
        return {"Attributes": {"ApproximateNumberOfMessages": "100"}}

    with patch(__name__ + ".aws", read_queue):
        partial = queues()
        assert partial["queuesSkipped"] == 1 and partial["queueError"] == "1 of 2 queues read. access denied"
        assert len(partial["queues"]) == 1 and partial["queues"][0]["visible"] == 100
    with patch(__name__ + ".aws", return_value={"QueueUrls": []}):
        assert queues() == {"queues": []}
    assert is_dead_letter("x-dlq-job-production") and is_dead_letter("FooDeadLetterQueue") and not is_dead_letter("production-default")
    metric = {"Dimensions": [{"Name": "QueueName", "Value": "orders-queue"}]}
    watch = dimension_values({"Metrics": [{"MetricStat": {"Metric": metric}}]})
    al = [{"name": "orders-queue-depth", "route": "chat", "watch": watch},
          {"name": "login-unhealthy", "route": "chat", "watch": {("TargetGroup", "targetgroup/k/1")}},
          {"name": "cpu", "route": "chat", "watch": {("ServiceName", "billing")}},
          {"name": "scale", "route": "scale", "watch": {("QueueName", "scale-only")}}]
    sv = [{"name": "orders", "tgs": []}, {"name": "orders-queue", "tgs": []},
          {"name": "login", "tgs": ["targetgroup/k/1"]}, {"name": "billing", "tgs": []}]
    qs = [{"name": "orders-queue"}, {"name": "scale-only"}, {"name": "billing"}]
    mark_watched(al, sv, qs)
    assert [s["watched"] for s in sv] == [False, False, True, True], sv
    assert [q["watched"] for q in qs] == [True, False, False], qs
    CFG["service_alarms"] = {"orders": ["orders-queue-depth"], "orders-queue": ["scale", "missing"]}
    mark_watched(al, sv, qs)
    assert sv[0]["watched"] and not sv[1]["watched"], sv
    assert place("Log archive: /ecs/svc-task subscription delivery failing", "AWS/Logs") == ("shop", "Log archive: svc-task")
    assert place("Log archive: cwl-archive-scheduler-task not delivering to S3", "AWS/Firehose") == ("shop", "Log archive: scheduler-task")
    assert place("acme-staging-dead-letters-staging-dlq-mail", "AWS/SQS") == ("queue", "staging-dlq-mail")
    assert place("acme-staging-queue-stalled-staging-sqs-mail", "AWS/SQS") == ("queue", "staging-sqs-mail")
    assert is_dead_letter("acme-api-staging-dead") and not is_dead_letter("deadline-reminders")
    role = "User: arn:aws:sts::1:assumed-role/AWSReservedSSO_ReadOnly_x/me is not authorized to perform: cloudwatch:DescribeAlarms on resource: y"
    assert explain("An error occurred (AccessDenied) ... " + role, ("cloudwatch", "describe-alarms")).endswith("not allowed to cloudwatch:DescribeAlarms.")
    assert "aws sso login" in explain("The SSO session associated with this profile has expired", ("ecs", "list-clusters"))
    assert explain("boom", ("sqs", "list-queues")) == "sqs list-queues: boom"
    assert waf_summary([{"acl": "a", "rule": "ALL", "blocked": 9}, {"acl": "b", "rule": "ALL", "blocked": 1}, {"acl": "a", "rule": "rate", "blocked": 7},
                        {"acl": "a", "rule": "quiet", "blocked": 0}, {"acl": "a", "rule": "bots", "blocked": 2}]) == \
        {"blocked": 10, "minutes": 15, "rules": [{"rule": "rate", "blocked": 7}, {"rule": "bots", "blocked": 2}]}
    got = crews([{"id": "a-1", "title": "Prod Acme_api_db_high_load keeps firing", "status": "open"},
                 {"id": "a-2", "title": "x", "status": "in_progress", "assignee": "eng", "labels": ["sentry-intake", "sentry=API-1", "area=a"]},
                 {"id": "a-3", "title": "cpu", "labels": ["alarm=short"]}, {"id": "a-4", "title": "unrelated short", "labels": ["review"]}],
                ["Acme_api_db_high_load", "short"])
    assert [(c["id"], c["alarm"], c["sentry"]) for c in got] == [("a-1", "Acme_api_db_high_load", None), ("a-2", None, "API-1"), ("a-3", "short", None)], got
    assert ms(datetime(2026, 12, 11, 19, 34, 15, 123000, tzinfo=timezone.utc)) == 1797017655123
    global TOKEN_FILE
    kept, kept_file, TOKEN_FILE = os.environ.pop("FEED_TOKEN", None), TOKEN_FILE, HERE / "no-such-file"
    try:
        assert web("GET", "/nope", "")[0] == 404 and web("POST", "/snapshot", "")[0] == 405 and web("GET", "/snapshot", "")[0] == 503
        assert web("GET", "/sprites/../feed/config.json", "")[0] == 404 and web("GET", "/sprites/..%2Fx.webp", "")[0] == 404
        kept_sprites, CFG["sprites"] = CFG["sprites"], ""
        assert web("GET", "/sprites/no-such-picture.webp", "")[0] == 404
        CFG["sprites"] = "https://example.org/pics/"
        got = handler({"rawPath": "/sprites/no-such-picture.webp", "requestContext": {"http": {"method": "GET"}}}, None)
        assert got["statusCode"] == 302 and got["headers"]["Location"] == "https://example.org/pics/no-such-picture.webp", got
        CFG["sprites"] = kept_sprites
        os.environ["FEED_TOKEN"] = "t" * 20
        TOOLS["_t"] = (lambda: {"ok": 1}, "")
        assert web("GET", "/_t", "")[0] == 401 and web("GET", "/_t", "Bearer " + "x" * 20)[0] == 401 and web("GET", "/_t", "t" * 20)[0] == 401
        assert web("GET", "/_t", "Bearer " + "t" * 20) == (200, "application/json", b'{"ok": 1}')
        got = handler({"rawPath": "/_t", "headers": {"Authorization": "Bearer " + "t" * 20}, "requestContext": {"http": {"method": "GET"}}}, None)
        assert got["statusCode"] == 200 and base64.b64decode(got["body"]) == b'{"ok": 1}' and got["headers"]["Cache-Control"] == "no-store", got
        assert handler({"rawPath": "/_t", "requestContext": {"http": {"method": "DELETE"}}}, None)["statusCode"] == 405
    finally:
        TOOLS.pop("_t", None)
        TOKEN_FILE = kept_file
        os.environ.pop("FEED_TOKEN", None)
        if kept is not None:
            os.environ["FEED_TOKEN"] = kept


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "serve"
    if mode == "selftest":
        selftest()
    elif mode == "web":
        serve_web(int(sys.argv[2]) if len(sys.argv) > 2 else 8377)
    elif mode in TOOLS:
        data = TOOLS[mode][0]()
        for s in data.get("screens", []):
            if s.get("image"):
                s["image"] = s["image"][:40] + "... (%d chars)" % len(s["image"])
        print(json.dumps(data, indent=1))
    else:
        serve()
