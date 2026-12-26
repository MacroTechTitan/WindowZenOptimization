#!/usr/bin/env bash
# Visual check of the v1.7 pages: makes a one-page PDF in .scratch, starts the
# preview server (no scheduler), opens the PDF through /api/pdf/open, and
# screenshots the viewer and the new Toolkit pages into .scratch/v17-*.png.
# Usage: bash scripts/preview-v17.sh [port]
set -uo pipefail
cd "$(dirname "$0")/.."
PORT="${1:-5077}"
mkdir -p .scratch/v17-preview
echo "Writing a one-page test PDF"
python - <<'PY'
body = b"BT /F1 36 Tf 72 700 Td (WindowZen v1.7 PDF test) Tj ET"
objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(body) + body + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
out, offs = bytearray(b"%PDF-1.4\n"), []
for i, o in enumerate(objs, 1):
    offs.append(len(out)); out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
x = len(out)
out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % o for o in offs)
out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, x)
open(".scratch/v17-preview/test.pdf", "wb").write(out)
PY
echo "Starting preview server on $PORT"
python -c "from app import app; app.run(host='127.0.0.1', port=$PORT, debug=False, use_reloader=False)" \
    > .scratch/v17-preview/server.log 2>&1 &
SERVER=$!
trap 'kill $SERVER 2>/dev/null' EXIT
for _ in $(seq 1 40); do curl -s -o /dev/null "http://127.0.0.1:$PORT/api/pdf/status" && break; sleep 0.5; done
PDF="$(cygpath -w "$PWD/.scratch/v17-preview/test.pdf")"
URL=$(curl -s -X POST -H "Content-Type: application/json" \
    --data "$(python -c "import json,sys; print(json.dumps({'path': sys.argv[1]}))" "$PDF")" \
    "http://127.0.0.1:$PORT/api/pdf/open" | python -c "import json,sys; print(json.load(sys.stdin)['url'])")
echo "viewer URL: $URL"
bash scripts/screenshot-chrome-realtime.sh "http://127.0.0.1:$PORT$URL" v17-pdf 1200,900 8000
for page in ${PAGES:-tk-pdf tk-backup tk-files tk-text}; do
    BUDGET_MS=6000 bash scripts/screenshot-chrome.sh "http://127.0.0.1:$PORT/app/$page" "v17-$page" 1400,1100
done
echo "done"
