---
edition: "Toán 10 - Kết nối tri thức với cuộc sống (Tập 1)"
volume: 1
chapter: "V"
lesson_id: "B13"
lesson_order: 13
title: "Các số đặc trưng đo xu thế trung tâm"
review_state: "confirmed"
---

## [T1_B13_DEF01] block_type=definition | printed_page=78 | pdf_page_index=78
Với mẫu số liệu $x_1, x_2, \dots, x_n$: Số trung bình là $\bar{x} = \frac{x_1 + x_2 + \dots + x_n}{n}$ (nếu cho dạng bảng tần số thì $\bar{x} = \frac{m_1 x_1 + \dots + m_k x_k}{n}$ với $n = m_1 + \dots + m_k$, tr. 78). Trung vị $M_e$ (tr. 79): sắp xếp các giá trị theo thứ tự không giảm $x_1 \le x_2 \le \dots \le x_n$; nếu $n$ lẻ thì $M_e = x_{\frac{n+1}{2}}$ (giá trị chính giữa); nếu $n$ chẵn thì $M_e = \frac{1}{2}\left(x_{\frac{n}{2}} + x_{\frac{n}{2}+1}\right)$ (trung bình cộng hai giá trị chính giữa). Ý nghĩa: trung vị $M_e$ không bị ảnh hưởng bởi giá trị bất thường (ngoại lệ), nên phản ánh xu thế trung tâm tốt hơn số trung bình khi mẫu có giá trị bất thường. Mốt $M_o$ (tr. 81): giá trị xuất hiện với tần số lớn nhất (mốt có thể không duy nhất, hoặc mẫu không có mốt nếu mọi giá trị có tần số bằng nhau; mốt còn xác định được cho dữ liệu định tính).

## [T1_B13_DEF02] block_type=definition | printed_page=80 | pdf_page_index=80 | linked=T1_B13_DEF01
Cách xác định tứ phân vị $Q_1, Q_2, Q_3$ của mẫu số liệu cỡ $n$ (SGK tr. 80): Bước 1 — Sắp xếp mẫu số liệu theo thứ tự không giảm. Bước 2 — Tìm trung vị; giá trị này là $Q_2$. Bước 3 — Tìm trung vị của nửa số liệu bên trái $Q_2$ (không bao gồm $Q_2$ nếu $n$ lẻ); giá trị này là $Q_1$ (tứ phân vị thứ nhất hay tứ phân vị dưới). Bước 4 — Tìm trung vị của nửa số liệu bên phải $Q_2$ (không bao gồm $Q_2$ nếu $n$ lẻ); giá trị này là $Q_3$ (tứ phân vị thứ ba hay tứ phân vị trên). Ý nghĩa: $Q_1, Q_2, Q_3$ chia mẫu đã sắp xếp thành bốn phần, mỗi phần chứa khoảng $25\%$ số giá trị.

## [T1_B13_FIG01] block_type=figure | printed_page=80 | pdf_page_index=80 | assets=T1_B13_FIG01_boxplot_stats.png | linked=T1_B13_DEF02
Hình biểu đồ hộp minh họa mẫu điểm kiểm tra ($n = 10$): $5, 6, 6, 7, 7, 7, 8, 8, 9, 10$, thể hiện đúng quy ước tứ phân vị SGK KNTT: giá trị nhỏ nhất $5$, tứ phân vị thứ nhất $Q_1 = 6$, trung vị $Q_2 = 7$, tứ phân vị thứ ba $Q_3 = 8$ và giá trị lớn nhất $10$.

## [T1_B13_EX01] block_type=worked_example | printed_page=80 | pdf_page_index=80 | linked=T1_B13_DEF01,T1_B13_DEF02
Ví dụ 2 và Ví dụ 3 (SGK tr. 79–81): (1) Lương hằng tháng (triệu đồng) của 1 giám đốc và 5 nhân viên là $4, 4, 4, 4, 4, 20$ (VD2 tr. 79): hai giá trị chính giữa đều bằng $4$ nên $M_e = 4$, phản ánh đúng mức lương nhân viên dù giá trị bất thường $20$ kéo số trung bình lên cao. (2) Hàm lượng Natri (mg) trong $100\text{ g}$ của $20$ loại ngũ cốc sắp xếp không giảm: $0, 50, 70, 100, 130, 140, 140, 150, 160, 180, 180, 180, 190, 200, 200, 210, 210, 220, 290, 340$ (VD3 tr. 80–81). Vì $n = 20$ chẵn nên $Q_2 = (180 + 180)/2 = 180$; nửa trái $10$ số có $Q_1 = (130 + 140)/2 = 135$; nửa phải $10$ số có $Q_3 = (200 + 210)/2 = 205$.

## [T1_B13_EXR01] block_type=exercise | printed_page=82 | pdf_page_index=82 | linked=T1_B13_DEF01,T1_B13_DEF02
Bài tập 5.7a và 5.10 (SGK tr. 82–83): (5.7a) Tìm số trung bình, trung vị, mốt và tứ phân vị của số điểm $5$ vận động viên bóng rổ ghi được: $9, 8, 15, 8, 20$. (5.10) Số chỗ ngồi của $5$ sân vận động V-League 2018 là Cẩm Phả $20\,120$, Thiên Trường $21\,315$, Hàng Đẫy $23\,405$, Thanh Hóa $20\,120$, Mỹ Đình $37\,546$; phân tích sự thay đổi của số trung bình, trung vị và mốt khi bỏ đi số liệu của sân Mỹ Đình.
