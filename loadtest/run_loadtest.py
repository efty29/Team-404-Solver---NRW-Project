"""Async load test: mixed read/write traffic against the API; reports throughput, latency percentiles
and error rate per endpoint, writes docs/LOADTEST_RESULTS.md.
Usage: python loadtest/run_loadtest.py --url http://127.0.0.1:8000 --users 25 --duration 30"""
import argparse, asyncio, random, time, statistics, json, pathlib
import httpx

DMAS = ["DMA-GUL-014", "DMA-DHN-003", "DMA-MDP-007", "DMA-UTT-011", "DMA-JTR-002", "DMA-BRD-005", "DMA-MOT-012", "DMA-MDP-019"]
MIX = [("GET /queue", 40), ("GET /dma/{id}", 25), ("GET /cases", 10), ("GET /health", 10), ("GET /metrics", 5),
       ("POST /ingest/citizen_reports", 7), ("POST /ingest/dma_metrics (invalid)", 3)]
BAD_CSV = "dma_id,ts,metered_consumption_kl,night_flow_kl_h,inflow_kl,data_quality_flags,ground_truth_tag\nDMA-XXX-999,bad,1,1,1,ok,\n"


def pick():
    r = random.uniform(0, sum(w for _, w in MIX))
    for n, w in MIX:
        r -= w
        if r <= 0:
            return n
    return MIX[0][0]


async def one(client, name, i):
    if name == "GET /queue":
        return await client.get("/queue")
    if name == "GET /dma/{id}":
        return await client.get(f"/dma/{random.choice(DMAS)}")
    if name == "GET /cases":
        return await client.get("/cases")
    if name == "GET /health":
        return await client.get("/health")
    if name == "GET /metrics":
        return await client.get("/metrics")
    if name == "POST /ingest/citizen_reports":
        rid = f"RPT-LT-{i:06d}"
        csv = ("report_id,ts,channel,text,language,landmark,dma_id_hint,lat,lon,duplicate_of\n"
               f"{rid},2025-12-01T18:{random.randint(0, 29):02d}:00Z,app,load test low pressure Beribadh,en,Beribadh,DMA-GUL-014,,,\n")
        return await client.post("/ingest/citizen_reports", files={"file": ("lt.csv", csv)})
    return await client.post("/ingest/dma_metrics", files={"file": ("bad.csv", BAD_CSV)})


async def user(client, stop, res, counter):
    while time.perf_counter() < stop:
        name = pick(); counter[0] += 1
        t0 = time.perf_counter()
        try:
            r = await one(client, name, counter[0]); ok = r.status_code < 500; code = r.status_code
        except Exception as e:
            ok, code = False, type(e).__name__
        res.setdefault(name, []).append(((time.perf_counter() - t0) * 1000, ok, code))


def pct(v, p):
    v = sorted(v); return v[min(len(v) - 1, int(round(p / 100 * (len(v) - 1))))]


async def main(a):
    res, counter = {}, [0]
    async with httpx.AsyncClient(base_url=a.url, timeout=30) as c:
        await c.get("/queue")  # warm
        t0 = time.perf_counter(); stop = t0 + a.duration
        await asyncio.gather(*[user(c, stop, res, counter) for _ in range(a.users)])
        wall = time.perf_counter() - t0
    rows, allv, errs, n = [], [], 0, 0
    for name, v in sorted(res.items()):
        lat = [x[0] for x in v]; e = sum(1 for x in v if not x[1])
        allv += lat; errs += e; n += len(v)
        rows.append((name, len(v), statistics.mean(lat), pct(lat, 50), pct(lat, 95), pct(lat, 99), max(lat), e))
    md = [f"# Load test results\n", f"- Target: `{a.url}` · {a.users} concurrent virtual users · {a.duration}s · traffic "
          + ("(reads only)" if len(MIX) == 5 else "(reads, valid ingest, deliberately invalid ingest)"), f"- Total requests: **{n}** · throughput **{n / wall:.1f} req/s** · "
          f"server errors (5xx / transport): **{errs} ({errs / max(n, 1):.2%})**",
          f"- Overall latency ms: p50 **{pct(allv, 50):.0f}**, p95 **{pct(allv, 95):.0f}**, p99 **{pct(allv, 99):.0f}**\n",
          "| endpoint | n | mean ms | p50 | p95 | p99 | max | errors |", "|---|---|---|---|---|---|---|---|"]
    md += [f"| {r[0]} | {r[1]} | {r[2]:.0f} | {r[3]:.0f} | {r[4]:.0f} | {r[5]:.0f} | {r[6]:.0f} | {r[7]} |" for r in rows]
    md.append("\nInvalid-ingest requests return HTTP 200 with every row rejected and logged (expected behaviour, not an error).")
    out = "\n".join(md)
    if a.append and pathlib.Path(a.out).exists():
        out = pathlib.Path(a.out).read_text(encoding="utf-8") + "\n\n" + out.replace("# Load test results", "## Run")
    print(out)
    if a.out:
        pathlib.Path(a.out).write_text(out + "\n", encoding="utf-8")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8000"); ap.add_argument("--users", type=int, default=25)
    ap.add_argument("--append", action="store_true")
    ap.add_argument("--reads-only", action="store_true", help="no ingest traffic (steady-state operator load)")
    ap.add_argument("--duration", type=int, default=30); ap.add_argument("--out", default="docs/LOADTEST_RESULTS.md")
    args = ap.parse_args()
    if args.reads_only:
        MIX[:] = [m for m in MIX if m[0].startswith("GET")]
    asyncio.run(main(args))
