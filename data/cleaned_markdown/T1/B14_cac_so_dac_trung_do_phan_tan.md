---
edition: "Toán 10 - Kết nối tri thức với cuộc sống (Tập 1)"
volume: 1
chapter: "V"
lesson_id: "B14"
lesson_order: 14
title: "Các số đặc trưng đo độ phân tán"
review_state: "confirmed"
---

## [T1_B14_DEF01] block_type=definition | printed_page=86 | pdf_page_index=86
Khoảng biến thiên $R = x_{\max} - x_{\min}$ (tr. 84, chỉ dùng hai giá trị lớn nhất và nhỏ nhất nên dễ bị ảnh hưởng bởi giá trị bất thường). Khoảng tứ phân vị $\Delta_Q = Q_3 - Q_1$ (tr. 85, đo độ phân tán của $50\%$ số liệu chính giữa). Phương sai của mẫu số liệu cỡ $n$ theo SGK Toán 10 KNTT là $s^2 = \frac{1}{n}\sum_{i=1}^{n}(x_i - \bar{x})^2$ và độ lệch chuẩn là $s = \sqrt{s^2}$ (tr. 86; chú ý một số tài liệu dùng $\hat{s}^2$ chia $n - 1$). Giá trị bất thường (ngoại lệ) được kiểm tra dựa vào khoảng tứ phân vị $\Delta_Q$.

## [T1_B14_THM01] block_type=theorem | printed_page=87 | pdf_page_index=87 | linked=T1_B14_DEF01
Phát hiện số liệu bất thường bằng biểu đồ hộp (SGK tr. 87): Các giá trị $x$ trong mẫu số liệu lớn hơn $Q_3 + 1,5\cdot\Delta_Q$ hoặc bé hơn $Q_1 - 1,5\cdot\Delta_Q$ được xem là giá trị bất thường (ngoại lệ).

## [T1_B14_EX01] block_type=worked_example | printed_page=86 | pdf_page_index=86 | linked=T1_B14_DEF01,T1_B14_THM01
Ví dụ 2, Ví dụ 3 và Ví dụ 4 (SGK tr. 85–87): (1) Số ghế trống rạp chiếu phim trong $9$ ngày sắp xếp không giảm: $7, 8, 11, 13, 15, 18, 19, 20, 22$ (VD2 tr. 85–86) có $Q_2 = 15$, nửa trái $7, 8, 11, 13 \Rightarrow Q_1 = (8 + 11)/2 = 9,5$, nửa phải $18, 19, 20, 22 \Rightarrow Q_3 = (19 + 20)/2 = 19,5$, nên $\Delta_Q = 19,5 - 9,5 = 10$. (2) Sĩ số $5$ lớp khối 10: $43, 45, 46, 41, 40$ (VD3 tr. 86) có $\bar{x} = 43$, $s^2 = \frac{0^2 + 2^2 + 3^2 + (-2)^2 + (-3)^2}{5} = \frac{26}{5} = 5,2$, $s = \sqrt{5,2} \approx 2,28$. (3) Hàm lượng Natri (mg) của $20$ loại ngũ cốc (VD4 tr. 87) có $Q_1 = 135$, $Q_3 = 205$, $\Delta_Q = 70$, nên $Q_1 - 1,5\cdot\Delta_Q = 30$ và $Q_3 + 1,5\cdot\Delta_Q = 310$; suy ra hai giá trị bất thường là $0\text{ mg}$ ($< 30$) và $340\text{ mg}$ ($> 310$).

## [T1_B14_EXR01] block_type=exercise | printed_page=88 | pdf_page_index=88 | linked=T1_B14_DEF01,T1_B14_THM01
Bài tập 5.15 và 5.16 (SGK tr. 88): (5.15) Cân nặng (kg) của $10$ trẻ sơ sinh: $2,977$; $3,155$; $3,920$; $3,412$; $4,236$; $2,593$; $3,270$; $3,813$; $4,042$; $3,387$; tính khoảng biến thiên, khoảng tứ phân vị và độ lệch chuẩn. (5.16) Tỉ lệ thất nghiệp (%) của $15$ quốc gia năm 2007: $7,8$; $3,2$; $7,7$; $8,7$; $8,6$; $8,4$; $7,2$; $3,6$; $5,0$; $4,4$; $6,7$; $7,0$; $4,5$; $6,0$; $5,4$; tìm các giá trị bất thường (nếu có).
