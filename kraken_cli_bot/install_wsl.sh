#!/usr/bin/env bash
# WSL: install official kraken-cli (minisign-verified) and run public checks. Credentials are NOT configured here.
set -euo pipefail
command -v minisign >/dev/null || sudo apt-get install -y minisign
TMP=$(mktemp -d); cd "$TMP"
ARCH=$(uname -m); T="kraken-cli-${ARCH}-unknown-linux-gnu.tar.gz"   # adjust if the release asset name differs
BASE=https://github.com/krakenfx/kraken-cli/releases/latest/download
curl --proto '=https' --tlsv1.2 -LsSfO "$BASE/$T" -LsSfO "$BASE/$T.minisig"
minisign -Vm "$T" -P RWQJue8SwPzZBZO8Up5ppAUqm0wM/gK5yjnam+Dbf7KbY0utkiO+7XCd
tar xzf "$T"; install -m755 "$(find . -name kraken -type f | head -1)" "$HOME/.local/bin/kraken"
export PATH="$HOME/.local/bin:$PATH"
kraken status -o json; kraken ticker BTCUSD -o json; kraken futures orderbook PF_XBTUSD -o json | head -c 400; echo
echo "Next (you, interactive, hidden key input): kraken setup"