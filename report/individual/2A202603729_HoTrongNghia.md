# Báo cáo Day 24 · Track 3 · Ho Trong Nghia · 2A202603729

Fork: https://github.com/Youngboy1609/K5-L3B-Track3-Day24-HoTrongNghia-2A202603729-MCP-A2A-AI-Gateway

Lớp L3B. Các số liệu dưới đây lấy từ bộ case `olist-v2` do đề cung cấp.

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: `2ed5cda` (created before any `fault=...` run)

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---:|---:|---|
| `fault=0` | 0 | 0 | Không tiêm lỗi nên không cần retry. |
| `fault=0.05` | Thấp | 0 | Phần lớn request sẽ không lỗi; retry tối đa 3 lần sẽ xử lý nhiều lỗi đơn lẻ. |
| `fault=0.2` | Cao | Trên 0 | Xác suất gặp lỗi liên tiếp trong cả 3 lần thử tăng lên. |

Sau khi chạy, hai dự đoán đầu đúng về retries. Ở `fault=0.05`, có 28 retries và một fallback, nên dự đoán không fallback sai. Ở `fault=0.2`, có 108 retries và một fallback. Lỗi tiêm ngẫu nhiên và ba lần retry có giới hạn, nên xác suất lỗi từng request không xác định chính xác số case fallback.

## 1. Thí nghiệm độ bền

Số liệu lấy từ `results/runs.csv` của workflow hash `40a7fea18f92`.

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---:|---:|---:|---:|---:|
| `fault=0` | `40a7fea18f92` | 410 | 410 | 0 | 0 | 0 |
| `fault=0.05` | `40a7fea18f92` | 409 | 437 | 28 | 1 | 1 |
| `fault=0.2` | `40a7fea18f92` | 407 | 515 | 108 | 1 | 1 |

Ở `fault=0`, 410 logical requests tạo 410 server calls, không retry và không fallback. Ở `fault=0.05`, 409 requests tạo 437 server calls, tức thêm 28 lần gọi do retry, và một request hết retry. Ở `fault=0.2`, 407 requests tạo 515 server calls, tức thêm 108 lần gọi do retry, và một case hết retry. `server_calls` lớn hơn `requests` vì một logical request có thể tạo tối đa ba lần gọi server. Request counts ở hai mức lỗi thấp hơn baseline vì case fallback sớm kết thúc phần điều tra.

Retry xử lý được lỗi tạm thời ở cả `fault=0.05` và `fault=0.2`, nhưng không bảo đảm mọi case thành công. Một lần chạy ngẫu nhiên cho thấy fallback có thể xuất hiện ở cả hai mức. Lần lỗi 20% fallback là `L3A_MOCK_072`; CLI trả `insufficient_evidence` thay cho kết luận không có bằng chứng đầy đủ.

## 2. Naive so với resilient (`day24 simulate`)

| Kịch bản | Naive | Naive calls | Resilient | Resilient calls | Retries | Deduplicated calls |
|---|---|---:|---|---:|---:|---:|
| `happy_path` | OK | 4 | OK | 4 | 0 | 0 |
| `transient_timeout` | Crash | 2 | OK | 3 | 1 | 0 |
| `server_503_twice` | Crash | 1 | OK | 4 | 2 | 0 |
| `hung_call` | OK | 2 | OK | 3 | 1 | 0 |
| `full_outage` | Crash | 2 | Fallback | 4 | 2 | 0 |
| `not_found` | Crash | 1 | Fallback | 1 | 0 | 0 |
| `bad_response` | Crash | 2 | Fallback | 2 | 0 | 0 |
| `duplicate_calls` | OK | 5 | OK | 2 | 0 | 3 |
| `llm_primary_down` | Crash | 1 | OK | 1 | 0 | 0 |
| `llm_bad_json` | Crash | 1 | OK | 1 | 0 | 0 |

Trong `server_503_twice`, naive crash sau một server call, còn resilient hoàn tất với 2 retries trên 4 calls. Trong `duplicate_calls`, resilient giảm 5 calls còn 2 và phục vụ 3 lần lặp từ idempotency cache. Bounded retry, timeout, fallback, LLM failover và idempotency giải thích khác biệt giữa các kịch bản.

## 3. Phân tích 3 case

### 3.1 `L3A_MOCK_007` · `insufficient_evidence`

Khách nói đã trả tiền nhưng chưa nhận phản hồi về đơn `17730abfa8d9d28e57620c6e99043790`. `order-agent` gọi `get_order`; gateway trả evidence `ev_MOCK_KQmVOy6n0EjhxHL5IkwMLPYCbtLuVbeD`. Dữ liệu đánh dấu order không tìm thấy, nên workflow dùng evidence về sự vắng mặt để trả `insufficient_evidence`, confidence `0.2`, không đề xuất hoàn tiền. Coordinator không suy diễn từ lời khách rằng đã có khoản thanh toán.

### 3.2 `L3A_MOCK_021` · `data_conflicts`

Khách báo đơn `be8e82214fcaada34c6b645f54e20737` đến muộn 22 ngày. Agent gọi `get_order`, `get_order_items`, `get_payments`, `get_shipment` và policy `late_delivery`, `data_sources`. Order và shipment có `delivered_at` khác nhau. Theo policy, workflow chọn nguồn shipment và ghi conflict `delivered_at` với `selected_source=shipment` và `POLICY_SELECTED_AUTHORITATIVE_SOURCE`. Kết luận là `late_delivery_logistics`, confidence `0.9`, bên chịu trách nhiệm là logistics provider, hoàn phí vận chuyển BRL 14.10. Trace liên kết sáu evidence refs với agent đã dùng từng ref.

### 3.3 `L3A_MOCK_017` · case còn chưa chắc

Khách thấy nhiều hơn một khoản trừ cho order `27e4b27a4dcfd36a9ef0fdfb2fd1d476` và yêu cầu hoàn phần dư. `payment-agent` so sánh các lần capture, authorization IDs và tổng tiền. Tổng capture khớp giá item cộng freight, còn authorization IDs không tạo cặp capture trùng. Workflow kết luận `valid_split_payment`, `no_action`, refund BRL 0.00. Đây là case mình chưa hoàn toàn chắc vì lời khách yêu cầu hoàn, trong khi bằng chứng hiện có chỉ hỗ trợ các khoản thanh toán hợp lệ. Với nhiều charge nhưng không có cùng authorization và amount, kết quả cần được người vận hành xem lại trước khi đóng khiếu nại.

## 4. Giới hạn

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu Olist có tình huống refund, charge trùng, overcharge và conflict được bổ sung | Kết luận về các tình huống bổ sung chỉ kiểm tra được trên dữ liệu sinh của lab, không đại diện tần suất ngoài thực tế. |
| Lời khiếu nại được sinh từ mẫu tiếng Anh | Bộ luật phân loại xử lý các mẫu đã có; câu tự do hoặc ngôn ngữ khác có thể bị đưa về `insufficient_evidence`. |
| Gateway chạy local với lỗi 503 tiêm theo xác suất | Số retries và fallback thay đổi giữa các lần chạy cùng fault rate; số đo này không mô phỏng đầy đủ mạng phân tán. |
| Scorer so kết quả với đáp án của bộ case | Điểm phản ánh đáp án và ràng buộc của benchmark, không phải phán quyết của nhân viên hỗ trợ khách hàng. |

## 5. Ghi nhận hỗ trợ

ChatGPT Codex hỗ trợ đọc yêu cầu, triển khai và rà soát code, lập trình solver và hai bonus. Tham khảo README, GUIDE, RUBRIC, RULES, contracts và tài liệu MCP Apps, AG-UI chính thức. Không có trao đổi với bạn học được ghi nhận trong báo cáo này.

## 6. Bonus

- **MCP Apps**: `advanced/mcp_apps/` có server review, UI và test in-process. Ảnh demo: [case review](../../advanced/mcp_apps/demo-review.png).
- **AG-UI**: `advanced/ag_ui/` có server SSE, UI timeline/chat, test thứ tự event và xử lý state patch. Ảnh demo: [agent timeline and chat](../../advanced/ag_ui/demo.png).
