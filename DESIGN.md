---
name: Foreign Flow Radar
description: Bảng điều khiển phân tích dòng tiền khối ngoại theo thời gian.
colors:
  canvas: "#0b1220"
  surface: "#101b2c"
  inset: "#0d1727"
  ink: "#edf4fc"
  muted: "#a2b4c9"
  rule: "#28384d"
  rule-strong: "#435774"
  masthead: "#0d1727"
  accent: "#a3b9d1"
  accent-hover: "#c5d5e6"
  control-ink: "#0b1220"
  buy: "#a1c8b5"
  sell: "#e4b394"
  heat-buy: "#528e7b"
  heat-sell: "#ac7959"
  heat-neutral: "#233248"
  missing: "#142034"
  detail: "#142338"
  selected: "#1c334c"
  warning: "#f1ca8c"
  error: "#ff9d9a"
  masthead-ink: "#edf4fc"
typography:
  display:
    fontFamily: "Segoe UI, system-ui, sans-serif"
    fontSize: "2.4rem"
    fontWeight: 700
    lineHeight: 1.08
    letterSpacing: "-0.028em"
  section:
    fontFamily: "Segoe UI, system-ui, sans-serif"
    fontSize: "1.16rem"
    fontWeight: 700
    lineHeight: 1.25
    letterSpacing: "-0.018em"
  metric:
    fontFamily: "Segoe UI, system-ui, sans-serif"
    fontSize: "1.65rem"
    fontWeight: 700
    letterSpacing: "-0.03em"
  body:
    fontFamily: "Segoe UI, system-ui, sans-serif"
    fontSize: "15px"
    lineHeight: 1.48
  label:
    fontFamily: "Segoe UI, system-ui, sans-serif"
    fontSize: "0.8rem"
    fontWeight: 650
rounded:
  swatch: "2px"
  cell: "3px"
  control: "7px"
  panel: "12px"
spacing:
  control-padding: "6px 11px"
  metric-padding: "12px 16px"
  panel-heading: "17px 17px 12px"
  panel-gap: "16px"
components:
  masthead:
    backgroundColor: "{colors.masthead}"
    textColor: "{colors.masthead-ink}"
  replay-button:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.control-ink}"
    rounded: "{rounded.control}"
    padding: "{spacing.control-padding}"
  replay-button-hover:
    backgroundColor: "{colors.accent-hover}"
  filter-select:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "{spacing.control-padding}"
  metric-panel:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.panel}"
    padding: "{spacing.metric-padding}"
  analysis-panel:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.panel}"
  heat-cell:
    rounded: "{rounded.cell}"
  detail:
    backgroundColor: "{colors.detail}"
    rounded: "{rounded.control}"
---

# Foreign Flow Radar

## Overview

**Creative North Star: "Bảng điều khiển phân tích dòng tiền"**

Nền xanh đen, chữ sáng và lưới mảnh phân lớp các vùng phân tích. Màu phân kỳ dành cho hướng dòng tiền. Các mốc thời gian, đơn vị và nguồn dữ liệu nằm sát số liệu cần đọc.

**Key Characteristics**

- Chữ đậm và khoảng cách tạo thứ bậc giữa tiêu đề, chỉ số và bảng.
- Bản đồ nhiệt dùng xanh ngọc cho mua ròng và cam cho bán ròng, với mốc 0% và màu bão hòa tại ±20%.
- Bộ lọc và trạng thái nguồn dữ liệu giữ nguyên ngôn ngữ tiếng Việt.

## Colors

Xanh lam đánh dấu hành động, liên kết và vòng lấy nét. Màu mua và bán có hai vai trò riêng trong mã hóa số liệu. Độ đậm màu ô nhiệt tỷ lệ với độ lớn của tỷ trọng cho đến ngưỡng bão hòa.

Nền xanh đen và bề mặt bảng xanh sẫm phân tầng nội dung. Đường kẻ chia cột và hàng. Ô có dấu gạch biểu thị dữ liệu thiếu, còn ô gần 0 nằm trên thang phân kỳ.

## Typography

Segoe UI dùng cho văn bản. Chữ số và mốc giờ dùng phông đơn cách. Tiêu đề trang lớn hơn tiêu đề bảng. Giá trị chỉ số, thời gian và số trong bảng dùng chữ số cùng độ rộng để dễ so sánh. Nhãn bộ lọc và tiêu đề cột dùng cỡ nhỏ hơn nội dung chính.

## Layout

Khung đọc rộng tối đa 1440px và chừa 40px mỗi bên ở kích thước desktop. Dải chỉ số có bốn cột, kế tiếp là bản đồ nhiệt và bảng xếp hạng theo tỷ lệ 1,85:1. Từ 1000px trở xuống, hai bảng xếp dọc và lề còn 22px mỗi bên. Từ 620px trở xuống, lề còn 14px, chỉ số chuyển thành lưới hai cột và bộ lọc xuống dòng.

Bảng giữ dữ liệu trên một dòng và cuộn ngang trong vùng riêng. Cột mã của bản đồ nhiệt bám cạnh trái khi cuộn.

## Elevation & Depth

Bề mặt phẳng dùng sắc nền và đường viền mảnh để phân lớp. Nền xanh lam sẫm nhấn thông tin chi tiết và hàng đang chọn.

## Shapes

Bảng có góc bo nhẹ. Các ô dữ liệu dùng góc bo nhỏ hơn để giữ nhịp lưới, còn mẫu màu trong chú giải thu nhỏ thêm một cấp.

## Components

### Thanh đầu trang và bộ lọc

Thanh đầu trang đặt biểu tượng ra-đa và tên ở trái, trạng thái nguồn ở phải. Dấu chấm đi cùng nhãn trạng thái bằng chữ. Bộ lọc dùng danh sách chọn gốc của trình duyệt với nhãn ở phía trên. Nút phát lại có nền xanh lam sáng và chữ tối. Điều khiển khả dụng có vòng lấy nét dày 2px, cách cạnh 3px.

### Dải chỉ số và bảng xếp hạng

Dải chỉ số đặt giá trị lớn giữa nhãn và mô tả đơn vị hoặc mẫu số. Bảng xếp hạng căn phải cột số và dùng dấu dương, âm để thể hiện chiều dòng tiền. Nút mã có gạch chân để thể hiện thao tác. Hàng đang chọn và phần chi tiết dùng bề mặt có độ sáng cao hơn bảng.

### Bản đồ dòng tiền

Mỗi ô có dữ liệu mang nhãn gồm mã, thời gian và tỷ trọng có dấu. Bản đồ có một điểm dừng Tab. Phím mũi tên di chuyển giữa các ô có dữ liệu và cuộn vùng bên trong để ô lấy nét hiện cạnh cột mã. Enter, Space hoặc thao tác chọn cập nhật cửa sổ và mã trong bảng xếp hạng. Viền sáng đánh dấu ô đã chọn. Biểu đồ cột bên dưới dùng trục đối xứng quanh 0 và đánh dấu cửa sổ đang xem.

## Do's and Don'ts

- Giữ mã chứng khoán, thời gian, đơn vị và dấu của số liệu dễ đọc khi cuộn bảng.
- Giữ ô thiếu dữ liệu có dấu gạch riêng và để các ô có dữ liệu mang nhãn đọc được.
- Dùng cùng chiều màu mua và bán trong bản đồ, chú giải và số liệu.
