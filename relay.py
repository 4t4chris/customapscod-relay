"""CustoMapsCoD relay: asks the game servers (UDP "getstatus", like the game) and publishes the answers for the site.
The site's hosting cannot ask them itself (UDP blocked), and o2switch also blocks the requests coming from
GitHub Actions: so the relay does not send anything to the site. It puts the answers in this repository
(branch "status", file status.json) and the site fetches them from GitHub.
Run by GitHub Actions (.github/workflows/relay.yml), started by the site, which gives the list of servers.
Environment:
  SERVERS            JSON list [{"host","port","proto"}] given by the site (empty: the last list is used)
  GH_TOKEN           the token of the workflow (to update the branch "status")
  GITHUB_REPOSITORY  owner/repo (set by GitHub)
"""
import base64, json, os, socket, subprocess, sys, tempfile, time, urllib.request
from concurrent.futures import ThreadPoolExecutor

ROUNDS = int(os.environ.get("ROUNDS", "4"))    # rounds in one run
PAUSE = int(os.environ.get("PAUSE", "60"))     # seconds between two rounds
TIMEOUT = 1.5                                  # seconds to wait for a server
REPO = os.environ.get("GITHUB_REPOSITORY", "")
TOKEN = os.environ.get("GH_TOKEN", "")
BRANCH = "status"


def server_list():
    """The servers to ask: given by the site, or else the last list kept in the branch "status"."""
    raw = os.environ.get("SERVERS", "").strip()
    if not raw:
        try:
            url = f"https://raw.githubusercontent.com/{REPO}/{BRANCH}/servers.json"
            with urllib.request.urlopen(url, timeout=15) as r:
                raw = r.read().decode("utf-8")
        except Exception:
            sys.exit("No list of servers: the site gives it when it starts the relay.")
    servers = []
    for s in json.loads(raw):
        host, port, proto = str(s.get("host", "")).strip(), int(s.get("port", 0)), str(s.get("proto", "q3"))
        if host and 0 < port < 65536 and proto in ("q3", "mohaa"):
            servers.append({"host": host, "port": port, "proto": proto})
    if not servers:
        sys.exit("The list of servers is empty.")
    return servers


def ask(server):
    host, port, proto = server["host"], server["port"], server["proto"]
    question = b"\xff\xff\xff\xff\x02getstatus\n" if proto == "mohaa" else b"\xff\xff\xff\xffgetstatus\n"
    raw, ping = b"", 0
    try:
        addr = socket.getaddrinfo(host, port, type=socket.SOCK_DGRAM)[0]
        with socket.socket(addr[0], socket.SOCK_DGRAM) as s:
            s.settimeout(TIMEOUT)
            t0 = time.monotonic()
            s.sendto(question, addr[4])
            raw, _ = s.recvfrom(65535)
            ping = round((time.monotonic() - t0) * 1000)
    except OSError:
        pass  # no answer = offline
    return {"host": host, "port": port, "proto": proto, "raw": base64.b64encode(raw).decode("ascii"), "ping": ping}


def publish(servers, results):
    """Replaces the branch "status" with one commit holding status.json and servers.json (no history kept)."""
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "status.json"), "w") as f:
            json.dump({"at": int(time.time()), "results": results}, f)
        with open(os.path.join(d, "servers.json"), "w") as f:
            json.dump(servers, f)
        git = lambda *a: subprocess.run(["git", "-C", d, *a], check=True, capture_output=True)
        git("init", "-q", "-b", BRANCH)
        git("config", "user.name", "relay-bot")
        git("config", "user.email", "relay-bot@users.noreply.github.com")
        git("add", "status.json", "servers.json")
        git("commit", "-q", "-m", "Game servers status")
        url = f"https://x-access-token:{TOKEN}@github.com/{REPO}.git"
        r = subprocess.run(["git", "-C", d, "push", "-q", "--force", url, f"{BRANCH}:{BRANCH}"], capture_output=True)
        if r.returncode != 0:
            raise RuntimeError("could not update the branch status")  # the git message may hold the address: not shown


def one_round(servers):
    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(ask, servers))
    publish(servers, results)
    online = sum(1 for r in results if r["raw"])
    print(time.strftime("%H:%M:%S"), f"{len(servers)} servers asked, {online} answered, published", flush=True)


if __name__ == "__main__":
    if not REPO or not TOKEN:
        sys.exit("GITHUB_REPOSITORY and GH_TOKEN must be set (they are, in GitHub Actions).")
    servers = server_list()
    failures = 0
    for i in range(ROUNDS):
        try:
            one_round(servers)
        except Exception as ex:  # GitHub may be busy for a moment: next round
            failures += 1
            print(time.strftime("%H:%M:%S"), "ERROR:", ex, flush=True)
        if i < ROUNDS - 1:
            time.sleep(PAUSE)
    sys.exit(1 if failures == ROUNDS else 0)
