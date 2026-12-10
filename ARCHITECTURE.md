# Architecture Record · Day 24 · Track 3

The fork name identifies class L3B. The implementation and experiments use the course starter's `olist-v2` case set and its `day24-l3a-output-v2` output contract.

## 1. System overview

`day24 run` loads one complaint at a time and calls `solve_case`. The coordinator sends case scoped requests through `ResilientGateway` to the MCP Evidence Gateway. Specialist responsibilities are represented by named actors and observable task, tool-consumption, and handoff events. The policy agent supplies the applicable business rule. The workflow emits a verifier event, then the CLI validates the output schema and writes the result and trace.

```text
Input → Coordinator → Order / Payment / Shipment / Refund agents
                            ↓ MCP evidence
                      Policy agent → Verifier → Output + Trace
```

## 2. Agent ownership

| Actor | Input | Responsibility | Tool access and handoff |
| --- | --- | --- | --- |
| Coordinator | Case ID, referenced order ID, complaint text | Select the order and route investigation from observed evidence and complaint topic | No direct tool call. Collects specialist results and assembles the output. |
| Order/item | Case ID and referenced order ID | Check order existence, status, items, amounts, shipping deadlines, and sellers | `get_order`, `get_order_items`. Handoff the order and item evidence to the coordinator. |
| Payment | Case ID and referenced order ID | Compare captured totals, authorizations, and amounts to item plus freight totals | `get_payments`. Handoff duplicate, excess, split, or unsupported-payment findings. |
| Shipment | Case ID and referenced order ID | Compare delivery dates and carrier handoff time with item deadlines | `get_shipment`. Handoff delay classification and shipment evidence. |
| Refund | Case ID and referenced order ID | Check whether a refund is pending or failed | `get_refunds`. Handoff refund status. |
| Policy | Case ID and selected topic | Retrieve the rule governing refunds, payment, late delivery, or source precedence | `get_policy`. Handoff the policy evidence used by the result. |
| Verifier | Draft result and evidence collected for the current case | Check confidence, cited references, entity IDs, refund totals, and whether status permits a refund. If a check fails, return `insufficient_evidence` for manual review. | No tools. Emit `verification_completed` with `PASS` or the failed check. The CLI validates the output schema. |

## 3. Agent communication

The coordinator correlates calls and handoffs by `case_id`, order ID, tool name, and decision code. Each specialist receives only the case and entity identifiers needed for its lookup. The workflow makes bounded sequential calls, so it has no agent loop or unbounded parallel work. `ResilientGateway` applies the configured 60 second call timeout and at most three attempts for transient errors. Trace events record `task_assigned`, `tool_result_consumed`, `handoff`, `policy_decided`, and `verification_completed`. The trace contains no prompt or private reasoning.

## 4. Evidence lifecycle

The gateway validates MCP response envelopes before the workflow uses their data. The workflow stores each server-issued `evidence_ref` with the case result and emits a matching `tool_result_consumed` event when it uses that evidence. The verifier emits the references used by the completed investigation. The CLI clears gateway cache entries after each case. A `found=false` response is evidence of absence and supports an `insufficient_evidence` result. The solver never opens mock world or server audit files.

## 5. Failure policy

| Failure | Retry | Result policy | Trace outcome |
| --- | --- | --- | --- |
| MCP timeout, 5xx, or 429 | Up to 3 attempts with exponential backoff and jitter | Exhaustion raises `GatewayError`; CLI records an `insufficient_evidence` fallback for that case | Fallback trace includes the tool failure kind. |
| Entity absent in source | No | Use the server response as evidence of absence and investigate or lower confidence | Consumed evidence and verifier result. |
| Invalid evidence response | No | Gateway rejects the response; do not use invented values | Case falls back through the CLI on `GatewayError`. |
| LLM error or invalid JSON | Not used by this rules based workflow | No LLM call is required for classification | No prompt is written to trace. |
| Order and shipment delivery dates disagree | No | Call `get_policy(data_sources)`, select the authoritative source, record the conflict, and calculate lateness from the selected source | Policy evidence and conflict details appear in the result. |
| Invalid assembled output | No | CLI schema validation fails the run instead of saving the invalid result | No finalized output for the invalid case. |

Retries are bounded and use stable idempotency keys in the existing gateway. Exhausted transient calls become an explicit insufficient-evidence fallback and never become guessed facts.

## 6. Output invariants

- Output matches the course-provided `day24-l3a-output-v2` schema and its `case_id` matches the input.
- Every evidence reference is obtained through the MCP gateway for the current case and appears in a `tool_result_consumed` trace event.
- Referenced order, item, seller, payment, and shipment IDs come from evidence returned for this case.
- `recommended_refund_brl` equals the sum of refund lines to two decimal places.
- `no_action` carries no refund and `action_required` carries a resolution action.
- `insufficient_evidence` has low confidence and no recommended refund.
- Confidence stays between 0 and 1 and is at most 0.3 for `insufficient_evidence`. Source conflicts state the field, both sources, selected authority, and resolution code. The verifier checks the business invariants before returning the result. The CLI validates the schema before writing it.

## 7. Reproducibility

The implementation uses Python 3.11 and dependencies declared in `pyproject.toml`. The mandatory workflow is deterministic rules over the MCP evidence and policy responses. The mock gateway injects random transient failures according to its configured fault rate. Reproduce the fault measurements by starting `day24 mock-server` with rates `0`, `0.05`, and `0.2`, then running `day24 run --note "fault=<rate>"`. The final submitted output must come from a separate server run without fault injection. API keys stay in the local ignored `.env` file.
