---
edition: "Toán 10 - Kết nối tri thức với cuộc sống (Tập 1)"
volume: 1
chapter: "I"
lesson_id: "B01"
lesson_order: 1
title: "Mệnh đề"
review_state: "confirmed"
---

## [T1_B01_DEF01] block_type=definition | printed_page=6 | pdf_page_index=6
Mệnh đề logic (gọi tắt là mệnh đề) là một câu khẳng định có tính đúng hoặc sai. Một mệnh đề không thể vừa đúng vừa sai. Câu nghi vấn, câu cầu khiến, câu cảm thán không phải là mệnh đề.

## [T1_B01_DEF02] block_type=definition | printed_page=7 | pdf_page_index=7 | linked=T1_B01_DEF01
Mệnh đề chứa biến là một câu khẳng định mà tính đúng sai của nó phụ thuộc vào giá trị của biến thuộc một tập hợp cho trước. Ví dụ: $P(n)$: '$n$ chia hết cho $2$' với $n \in \mathbb{N}$ là mệnh đề chứa biến; khi $n = 4$ thì $P(4)$ là mệnh đề đúng.

## [T1_B01_DEF03] block_type=definition | printed_page=7 | pdf_page_index=7 | linked=T1_B01_DEF01
Mệnh đề phủ định của mệnh đề $P$, kí hiệu $\overline{P}$, là mệnh đề có tính đúng sai ngược với $P$: nếu $P$ đúng thì $\overline{P}$ sai, nếu $P$ sai thì $\overline{P}$ đúng.

## [T1_B01_THM01] block_type=theorem | printed_page=8 | pdf_page_index=8 | linked=T1_B01_DEF01
Mệnh đề kéo theo $P \Rightarrow Q$ ('Nếu $P$ thì $Q$') chỉ sai khi $P$ đúng và $Q$ sai, và đúng trong mọi trường hợp còn lại. Khi $P \Rightarrow Q$ là một định lí đúng, ta nói $P$ là giả thiết (điều kiện đủ để có $Q$) và $Q$ là kết luận (điều kiện cần để có $P$).

## [T1_B01_DEF04] block_type=definition | printed_page=9 | pdf_page_index=9 | linked=T1_B01_THM01
Mệnh đề $Q \Rightarrow P$ gọi là mệnh đề đảo của $P \Rightarrow Q$. Nếu cả hai mệnh đề $P \Rightarrow Q$ và $Q \Rightarrow P$ cùng đúng thì ta nói $P$ và $Q$ là hai mệnh đề tương đương, kí hiệu $P \Leftrightarrow Q$ ('$P$ khi và chỉ khi $Q$').

## [T1_B01_DEF05] block_type=definition | printed_page=10 | pdf_page_index=10 | linked=T1_B01_DEF02,T1_B01_DEF03
Kí hiệu phổ biến $\forall$ đọc là 'với mọi' và kí hiệu tồn tại $\exists$ đọc là 'tồn tại'. Phủ định của mệnh đề '$\forall x \in X, P(x)$' là mệnh đề '$\exists x \in X, \overline{P(x)}$'; phủ định của '$\exists x \in X, P(x)$' là '$\forall x \in X, \overline{P(x)}$'.

## [T1_B01_EX01] block_type=worked_example | printed_page=9 | pdf_page_index=9 | linked=T1_B01_THM01,T1_B01_DEF04
Ví dụ 1: Xét mệnh đề $P$: 'Tứ giác $ABCD$ là hình thoi' và $Q$: 'Tứ giác $ABCD$ có hai đường chéo vuông góc với nhau'. Mệnh đề $P \Rightarrow Q$ đúng, nhưng mệnh đề đảo $Q \Rightarrow P$ sai vì hai đường chéo vuông góc chưa chắc cắt nhau tại trung điểm mỗi đường. Do đó $P$ và $Q$ không tương đương.

## [T1_B01_EX02] block_type=worked_example | printed_page=10 | pdf_page_index=10 | linked=T1_B01_DEF05
Ví dụ 2: Xét mệnh đề $M$: '$\forall x \in \mathbb{R}, x^2 + 1 > 0$'. Vì $x^2 \ge 0$ với mọi số thực $x$ nên $x^2 + 1 \ge 1 > 0$, vậy $M$ đúng. Mệnh đề phủ định là $\overline{M}$: '$\exists x \in \mathbb{R}, x^2 + 1 \le 0$' (mệnh đề sai).

## [T1_B01_ACT01] block_type=activity | printed_page=6 | pdf_page_index=6 | linked=T1_B01_DEF01,T1_B01_DEF02
Hoạt động khám phá: Phân loại 4 câu cho trên phiếu học tập thành mệnh đề đúng, mệnh đề sai, mệnh đề chứa biến và câu không phải mệnh đề; nêu một giá trị của biến làm mệnh đề chứa biến trở thành mệnh đề đúng.

## [T1_B01_EXR01] block_type=exercise | printed_page=11 | pdf_page_index=11 | linked=T1_B01_DEF05,T1_B01_EX02
Bài tập luyện tập: Dùng kí hiệu $\forall$ hoặc $\exists$ để viết các mệnh đề sau, lập mệnh đề phủ định và xét tính đúng sai: (a) Mọi số thực cộng với số đối của nó đều bằng $0$; (b) Có một số tự nhiên $n$ sao cho $n^2 = 5$.
