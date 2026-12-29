# Nobody's coming

An alarm map drawn as a science-fiction base. Every structure is one service or job with all of its
CloudWatch alarms. It burns while an alarm fires, and its colour says who gets told. The title is the
point: the map shows what is on fire with nobody coming, and what no alarm watches at all.

![The map in demo mode](docs/demo.jpg)

It is one page (`index.html`) and a small read-only feed (`feed/feed.py`) that reads your AWS account.
Nothing is installed in AWS and nothing is written there.

## Quick start

```bash
git clone https://github.com/MaximPetrusenko/nobodys-coming.git
cd nobodys-coming
./install.sh
python3 feed/feed.py web
```

Open http://127.0.0.1:8377/ and paste the token from `feed/.token` when the page asks. The page keeps
it in your browser, so it asks once.

`install.sh` checks the requirements, asks which AWS profile and region to read, writes
`feed/config.json` and an access token, and reads your account once to show what it found:

```
Wrote feed/config.json (profile my-profile, region eu-west-1).
Wrote a new access token to feed/.token (only you can read the file).
selftest ok
Reading AWS once (read-only, takes up to half a minute)...
  70 alarms (1 firing), 10 services, 34 queues.
```

To skip the questions: `./install.sh --profile my-profile --region eu-west-1`.

Want to look before you install? Open `index.html` straight from the folder: it runs as a demo.

## Requirements

| Need | Why |
|---|---|
| macOS (tested) or Linux (not yet tested) | The feed is a Python script; the install script is bash |
| Python 3.9 or newer | Standard library only, nothing to `pip install` |
| [AWS CLI v2](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html), with a signed-in profile | The feed reads through it |
| Read access to CloudWatch alarms, ECS and SQS | See [AWS access](#aws-access) |
| A current browser | The map is a canvas page |

Optional:

| Extra | What it adds |
|---|---|
| Claude desktop app | The map inside Claude, with a Sentry issue queue and desktop notifications |
| Google Chrome on macOS | Pictures of your sites on the two big screens |
| An AWS Lambda | One web address for the whole team |

## What is on the map

| On the map | What it is |
|---|---|
| Structures, by district | Alarms grouped by service or job: ECS services, scheduled jobs, databases, queues, load balancers, Lambdas |
| Fire, soot, yellow beacon | In alarm now, fired in the last 7 days, an autoscaling alarm doing its job |
| Low, dull flame | In alarm for more than a day, so a fire that has just started stands out beside it |
| Dark, unlit structures | An alarm with no data; darker still, a service or queue that no alarm watches |
| Red crates at the depot | Messages sitting in dead-letter queues |
| Crates at the command centre | Unresolved Sentry issues (inside Claude only) |
| Monsters at the wall | Requests the web firewall blocked in the last 15 minutes |
| Dropships, workers, trucks | Deploys, running tasks, queue depth |
| Two big screens | Whether two sites of yours answer, with a picture of each |

Panel colours group alarms by pager, other action, autoscaling only or no direct notification.
The card lists the configured actions. A Lambda invocation or SNS publish alone cannot tell the map
who received a message. An EC2 reboot without a notification still counts as a fire.

## A closer look

These pictures use a made-up account ("acme") fed to the page in place of AWS.

![The map with a live feed: three fires, dead letters at the depot, a deploy, both sites up](docs/live.jpg)

Three alarms are firing: one has an agent crew on it, one goes to nobody, and one has been burning for
over a day. The depot holds 92 dead letters, and the nine monsters outside stand for 380 requests the
firewall blocked.

![Close-up of the garrison and the clock quarter](docs/detail.jpg)

Up close: a dropship over a service that is deploying, a crew at the fire, a dark hangar for a service
no alarm watches, and monsters at the wall.

![The card of one structure, listing its alarms](docs/card.jpg)

Click a structure for its card: where its alarms go, which are firing and for how long, how often it
fired this week, and who is working on it.

## AWS access

The profile needs these read actions and nothing else:

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Action": [
      "cloudwatch:DescribeAlarms",
      "cloudwatch:DescribeAlarmHistory",
      "cloudwatch:ListMetrics",
      "cloudwatch:GetMetricStatistics",
      "ecs:ListClusters",
      "ecs:ListServices",
      "ecs:DescribeServices",
      "sqs:ListQueues",
      "sqs:GetQueueAttributes"
    ],
    "Resource": "*"
  }]
}
```

A dedicated role with only this policy, assumed from your normal sign-in, is enough. A section the
profile may not read is left out and named on the page; the rest still shows. If a sign-in has
expired, the page says which `aws sso login` command to run.

## Settings

`feed/config.json` (yours, not tracked by git; `feed/config.example.json` is the template):

| Key | Meaning |
|---|---|
| `profile`, `region` | The AWS CLI profile and region to read |
| `aws` | Full path of the `aws` command |
| `pager_topic_hint` | An SNS topic whose name contains this counts as paging someone (default `opsgenie`) |
| `name_prefixes` | Prefixes your alarm names start with, for example `["acme-api-", "acme-"]`. They are cut off before alarms are grouped into structures |
| `service_words` | Words that mark an alarm as belonging to a service, for names the rules below miss |
| `service_alarms` | Exact ECS service names mapped to lists of alarm names for indirect monitoring, for example `{"orders-worker": ["orders-queue-depth"]}` |
| `screens` | Two site addresses for the big screens: `{"app": "https://...", "portal": "https://..."}` |
| `screens_for` | Per-profile site addresses, so the screens follow the environment shown |

The feed re-reads the file when it changes.

### Which resources count as watched

The feed matches an ECS service by its `ServiceName` or a load balancer `TargetGroup`, and an SQS
queue by its `QueueName`. Similar names alone no longer count. If you previously relied on the name
match for workers monitored through queues or logs, add those links to `service_alarms` in
`feed/config.json`. The named alarm must exist. Scaling-only alarms do not count.

### How alarms are sorted

Each alarm goes to a district by its CloudWatch namespace first, then by words in its name:

| District | Alarms that land there |
|---|---|
| Garrison (services) | `AWS/ECS`, Container Insights; names with `cpu`, `oom`, `memory`, `task`; per-service load-balancer alarms |
| Clock quarter (scheduled jobs) | `AWS/Events`, `AWS/Scheduler`; names with `schedul` |
| Vaults (data) | `AWS/RDS`, OpenSearch, ElastiCache; names with `db`, `rds`, `redis`, `valkey`, `elasticsearch` |
| Depot (queues) | `AWS/SQS`; names with `queue` or `deadletter` |
| City gate | Load balancers, CloudFront, the web firewall; names with `5xx`, `latency`, `unhealthy` |
| Workshops | Everything else, such as Lambda and log alarms |

Alarms that end in the same kind of word (`-queue-depth`, `-oom`, `-cpu-burst` and so on) and share
the rest of the name share one structure. An alarm that fits no pattern gets its own structure under
its full name, so nothing is hidden. `python3 feed/feed.py selftest` checks the rules.

## Inside the Claude desktop app

The feed is also a local MCP server, so the page can run as a Claude artifact with a live Sentry queue
beside the map.

1. Add the feed to the Claude desktop app's config under `mcpServers`, then quit the app fully and
   reopen it:

   ```json
   "alarm-city": {"command": "/usr/bin/python3", "args": ["/full/path/to/feed/feed.py"]}
   ```

2. In the app, ask Claude to publish `index.html` with the `sprites/` folder as an artifact that may
   use the `alarm-city` server (tools `snapshot` and `screens`) and, if you use it, the Sentry
   connector's issue search.

A change to the feed's code needs the app restarted; a change to `config.json` does not.

## One address for the team

`web` listens on your own machine only. To share the map, run the same file as an AWS Lambda behind a
function URL:

- Zip `feed/feed.py`, `index.html` and `sprites/` at one folder level. Handler `feed.handler`, any
  current Python runtime (it uses the `boto3` the runtime ships), timeout 60 seconds.
- Give the function's role the policy from [AWS access](#aws-access).
- Environment: `FEED_TOKEN` (20 characters or more), `FEED_REGION`, `FEED_NAME` (shown on the page,
  for example `staging`), and optionally `FEED_NAME_PREFIXES`, `FEED_SERVICE_WORDS` (comma-separated)
  and `FEED_PAGER_TOPIC_HINT`. Inside a Lambda the feed uses the function's role, not a profile.
- Leave `config.json` and `.token` out of the zip.
- A zip of only `feed/feed.py` and `index.html` works too (both are text, which suits tools that build
  the zip from downloaded files): set `FEED_SPRITES` to the address the `sprites/` folder is published
  at, and the function redirects picture requests there.

| Address | Answer | Open to |
|---|---|---|
| `/`, `/sprites/*.webp` | The page and its pictures | Anyone: they hold no data |
| `/snapshot`, `/screens` | The data, as JSON | Requests with `Authorization: Bearer <token>` |

With no token set, no data is served at all. The web version has no Sentry queue and no site pictures.

## Commands

```
python3 feed/feed.py web [port]  # the map and its data on http://127.0.0.1:8377/
python3 feed/feed.py snapshot    # print alarms, history, services, queues, firewall counts once
python3 feed/feed.py screens     # print the site checks once
python3 feed/feed.py selftest    # check the sorting rules and the token check
python3 feed/feed.py             # MCP server on stdin/stdout (what the Claude app starts)
```

## The art

Sprites are painted locally with FLUX.2 klein through mflux, over simple shape guides, so every
structure keeps the same camera angle.

```
python3 art/export_guides.py                 # shape guides from art/vector.html
<mflux python> art/paint.py NAME[:SEED]      # paint one sprite (no names = everything unpainted)
<mflux python> art/cut.py [NAME ...]         # cut out, recolour, write sprites/ and the table in index.html
```

`art/fetch.py` downloads the model. `cut.py` also shifts the painted colours to the map's palette.

## Licence

MIT. See [LICENSE](LICENSE).
