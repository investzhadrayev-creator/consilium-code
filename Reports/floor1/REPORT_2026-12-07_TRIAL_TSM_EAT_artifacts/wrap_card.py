import sys, json
sys.path.insert(0, "/home/runner/work/consilium-code/consilium-code/tools")
import floor1_card as fc
orig = fc.tiingo_prices
log = []
def one_shot(ticker, token, as_of, retries=0):
    log.append(ticker)
    return orig(ticker, token, as_of, retries=0)
fc.tiingo_prices = one_shot
rc = fc.main(sys.argv[1:])
json.dump({"tiingo_calls": log, "n": len(log)}, open("/tmp/run/tiingo_calls_card_"+("tsm" if "--tickers" in sys.argv else "full")+".json", "w"))
print("TIINGO_CALLS", len(log), file=sys.stderr)
sys.exit(rc)
