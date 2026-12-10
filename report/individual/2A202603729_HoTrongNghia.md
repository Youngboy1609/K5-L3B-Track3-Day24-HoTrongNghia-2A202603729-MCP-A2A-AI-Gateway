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

Ở bản nộp cuối, `fault=0` có 0 retry và 0 fallback, `fault=0.05` có 9 retries và 0 fallback, còn `fault=0.2` có 90 retries và một fallback. Các kết quả này phù hợp với dự đoán. Lượt đo trước trên hash `40a7fea18f92` từng có một fallback ở `fault=0.05`, nên kết quả của một lượt đo không bảo đảm kết quả cho lần chạy khác. Lỗi được tiêm ngẫu nhiên và số lần thử có giới hạn.

## 1. Thí nghiệm độ bền

Số liệu lấy từ `results/runs.csv` của workflow hash `4cd7164bf3dc`. CSV giữ các lượt đo trên những phiên bản trước. Ba điều kiện được chạy lại sau khi bổ sung verifier kiểm tra evidence, confidence và tính nhất quán của kết quả, để số liệu thí nghiệm và ZIP cùng dùng bản solver nộp cuối.

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---:|---:|---:|---:|---:|
| `fault=0` | `4cd7164bf3dc` | 410 | 410 | 0 | 0 | 0 |
| `fault=0.05` | `4cd7164bf3dc` | 410 | 419 | 9 | 0 | 0 |
| `fault=0.2` | `4cd7164bf3dc` | 408 | 498 | 90 | 1 | 1 |

Ở `fault=0`, 410 request tạo 410 lần gọi server. Ở `fault=0.05`, 410 request tạo 419 lần gọi server, thêm 9 lần do retry, và không request nào hết lượt thử. Ở `fault=0.2`, 408 request tạo 498 lần gọi server, thêm 90 lần do retry. Có một request hết lượt thử và kích hoạt fallback. So với `fault=0`, số request giảm từ 410 xuống 408 ở mức lỗi 20% vì case fallback kết thúc sớm. Mỗi request có thể gọi server tối đa ba lần, gồm lần đầu và các lần thử lại.

Ở lượt đo 20%, case `L3A_MOCK_057` hết lượt thử và CLI trả `insufficient_evidence`. Lượt `final` được chạy trên mock server mới, không tiêm lỗi. Cả 100 case có output, với 0 gateway fallback.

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

Khách nói đã trả tiền nhưng chưa nhận phản hồi về đơn `17730abfa8d9d28e57620c6e99043790`. `order-agent` gọi `get_order` và nhận evidence `ev_MOCK_zjMqT-NU8fbZnUWXR2zWUXfJtLD7RMil`. Gateway đánh dấu đơn không tìm thấy. Workflow trả `insufficient_evidence`, confidence `0.2` và đề xuất hoàn 0 BRL vì chưa có bằng chứng về khoản thanh toán.

### 3.2 `L3A_MOCK_021` · `data_conflicts`

Khách báo đơn `be8e82214fcaada34c6b645f54e20737` đến muộn 22 ngày. Agent gọi `get_order`, `get_order_items`, `get_payments`, `get_shipment` và policy `late_delivery`, `data_sources`. Order và shipment có `delivered_at` khác nhau. Theo policy, workflow chọn nguồn shipment và ghi conflict `delivered_at` với `selected_source=shipment` và `POLICY_SELECTED_AUTHORITATIVE_SOURCE`. Kết luận là `late_delivery_logistics`, confidence `0.9`, bên chịu trách nhiệm là logistics provider, hoàn phí vận chuyển BRL 14.10. Trace liên kết sáu evidence refs với agent đã dùng từng ref.

### 3.3 `L3A_MOCK_017` · case còn chưa chắc

Khách thấy nhiều hơn một khoản trừ cho đơn `27e4b27a4dcfd36a9ef0fdfb2fd1d476` và yêu cầu hoàn phần dư. `get_payments` (`ev_MOCK_VZP468mWlprkq5qbAIhsA1j3_vU01qwB`) cho thấy hai khoản 8,49 và 147,33 BRL, tổng 155,82 BRL. `get_order_items` (`ev_MOCK_NnSjmIAuREixP97Le15fRTh0FFIB2PTT`) cho thấy giá hàng 125,90 BRL và phí vận chuyển 29,92 BRL, cũng tổng 155,82 BRL. Hai khoản có authorization khác nhau. Workflow kết luận `valid_split_payment`, `no_action`, hoàn 0 BRL. Mình vẫn chưa chắc về phần khách thấy trên sao kê vì mock gateway chỉ cung cấp bản ghi capture. Người vận hành có thể đối chiếu sao kê trước khi đóng khiếu nại.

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
- **AG-UI**: Demo case 014 với mock gateway ở `fault=0.05`. `get_order_items` thử lại một lần, trạng thái chuyển `done`, và chat trả lời 121,42 BRL từ kết quả của phiên đó. Test HTTP gửi câu hỏi tới các `threadId` riêng và kiểm tra mỗi phiên giữ đúng output. [Ảnh demo](../../advanced/ag_ui/demo.png).
