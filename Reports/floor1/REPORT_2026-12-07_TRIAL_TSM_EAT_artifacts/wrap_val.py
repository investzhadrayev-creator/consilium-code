import sys, json
sys.path.insert(0, "/home/runner/work/consilium-code/consilium-code/tools")
import valuation_gather as G
orig = G._tiingo
log = []
def one_shot(path, token, retries=0):
    log.append(path.split("?")[0])
    return orig(path, token, retries=0)
G._tiingo = one_shot
import valuation
rc = valuation.main(sys.argv[1:])
json.dump({"tiingo_calls": log, "n": len(log)}, open("/tmp/run/tiingo_calls_valuation.json", "w"))
print("TIINGO_CALLS", len(log), file=sys.stderr)
sys.exit(rc)
