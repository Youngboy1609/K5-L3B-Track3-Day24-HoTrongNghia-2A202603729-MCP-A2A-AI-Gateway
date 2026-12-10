# ruff: noqa: E501

REVIEW_URI = "ui://case-review/review.html"

REVIEW_HTML = r'''<!doctype html>
<meta charset="utf-8">
<title>Case review</title>
<style>body{font:14px system-ui;margin:20px;max-width:760px}pre{white-space:pre-wrap;background:#f4f6f8;padding:12px;border-radius:8px}button{padding:8px 12px}</style>
<h1>Case review</h1><p id="status">Waiting for a case.</p><button id="flag" hidden>Flag for follow-up</button><pre id="details"></pre>
<script>
(() => {
  const parentWindow = window.parent;
  const status = document.getElementById("status");
  const details = document.getElementById("details");
  const flag = document.getElementById("flag");
  let current = null;
  const send = (message) => parentWindow.postMessage(message, "*");
  window.addEventListener("message", (event) => {
    if (event.source !== parentWindow || event.data?.jsonrpc !== "2.0") return;
    const message = event.data;
    if (message.id === 1 && message.result) {
      send({jsonrpc:"2.0", method:"ui/notifications/initialized"});
      return;
    }
    if (message.method !== "ui/notifications/tool-result") return;
    const payload = message.params?.content?.find((item) => item.type === "text")?.text;
    const structured = message.params?.structuredContent;
    try { current = structured || JSON.parse(payload || "null"); } catch (_) { current = null; }
    if (!current) { status.textContent = "No review result"; return; }
    status.textContent = `Case ${current.case_id} · ${current.assessment?.primary_issue || "unknown"}`;
    details.textContent = JSON.stringify(current, null, 2);
    flag.hidden = false;
    send({jsonrpc:"2.0", method:"ui/notifications/size-changed", params:{width:760,height:620}});
  });
  flag.addEventListener("click", () => {
    if (!current) return;
    send({jsonrpc:"2.0", id:2, method:"tools/call", params:{name:"flag_case", arguments:{case_id:current.case_id, reason_code:"HUMAN_REVIEW"}}});
    status.textContent += " · flagged";
  });
  send({jsonrpc:"2.0", id:1, method:"ui/initialize", params:{appInfo:{name:"case-review",version:"1.0"},appCapabilities:{},protocolVersion:"2026-01-26"}});
})();
</script>'''
