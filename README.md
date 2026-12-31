# Beemi CapCut

Bộ công cụ dựng hàng loạt video TikTok kệ gỗ khung sắt Beemi, ghi thẳng vào project CapCut Desktop. Chạy trên Windows và Mac.

Mỗi video dọc dài khoảng 17 giây: 6 cảnh cùng một buổi quay, 3 cụm chữ khớp với hình, logo, nhạc nền và chỉnh màu.

## Bắt đầu

1. Tải kho này về máy có cài CapCut Desktop. Trên Windows nên để ở `C:\Beemi_CapCut`.
2. Mở thư mục bằng AI chạy được lệnh trên máy (Claude Code, Antigravity, Cursor...).
3. Nhắn: **"Đọc file kebanbeemi.md rồi làm theo"**.

AI sẽ kiểm tra máy, hỏi thư mục source, phân loại clip, dựng thử 1 video cho bạn duyệt rồi mới làm cả đợt.

Muốn tự kiểm tra máy:

```
cd code
python kiem_tra_may.py
```

## Cần có

- CapCut Desktop, bản đã kiểm chứng là 9.5.0
- Python 3.10 trở lên
- ffmpeg
- Một thư mục source gồm:
  - clip quay dọc bằng DJI Pocket 3, màu D-Log M, mỗi buổi quay một thư mục
  - thư mục `nhạc/` chứa file `.mp3`
  - logo `.png`, tên có chữ "logo", ví dụ `logo_beemi_pill.png`

Kho này không kèm video, nhạc và logo.

## Trạng thái

Cách dựng đã dùng thật trên Mac. Bộ dành cho máy mới đã diễn tập trên môi trường giả lập, **chưa chạy thử bằng CapCut Windows thật**. Video đầu tiên trên mỗi máy phải mở ra xem kỹ.

## Thư mục

| Đường dẫn | Nội dung |
|---|---|
| `kebanbeemi.md` | Hướng dẫn đầy đủ cho AI |
| `code/` | Các script |
| `tai_nguyen/lut/` | LUT của DJI Pocket 3 |

Cấu hình, nhãn clip, bản sao lưu và ảnh duyệt của từng máy không được đưa lên kho này.
