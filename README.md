# Antigravity Theme Studio

Bộ công cụ tùy biến giao diện trực quan cho **Google Antigravity 2.x** trên Windows (`%LOCALAPPDATA%\Programs\Antigravity`), viết hoàn toàn bằng **Python 3 stdlib** (ko cần Node.js/npm hay cài thêm thư viện ngoài).

## Tính năng chính

1. **Combo Nhân vật (1-Click) & 10 Preset màu (Dark / Light):**
   - Tích hợp sẵn **2** bộ combo đồng bộ màu sắc + mascot + hình nền: **Kazama Iroha** (vàng cát • xanh Haori + *Pokobe Minimal*) và **Shirakami Fubuki** (trắng tuyết • xanh băng • vàng ngô + *Sukonbu Minimal*).
   - Gồm **10** preset tối ưu sẵn: `Kazama Iroha`, `Shirakami Fubuki`, `Kanagawa Wave`, `Sakura Dusk`, `Tokyo Night`, `Catppuccin Mocha`, `Midnight Aqua`, `Cyber Neon`, `Everforest`, `Minimal Glass`, kèm chỉnh màu thủ công, Custom CSS vs Export/Import `.json`.
2. **Mascot & Avatar Chat riêng cho Agent / User:**
   - Thư viện mascot phẳng tối giản vẽ sẵn đặt trực tiếp trong `assets/`: **Pokobe Minimal** (`agent_avatar_pokobe_minimal.png`), **Sukonbu Minimal** (`agent_avatar_sukonbu_minimal.png`), vs **Ngôi sao SVG**.
   - Hỗ trợ chế độ **Topper** (`22–80px`) gắn khít viền trên trái khung chat Agent giữ chuẩn tỉ lệ ảnh, cùng các chế độ sticker **Clean / Peek** và tùy chọn Avatar User thu gọn.
3. **Hình nền (Wallpaper) & Khung kính tối ưu hiệu năng:**
   - Kéo thả ảnh `PNG / JPG / WEBP / GIF động / SVG` (tối đa 15 MB), tự động nén sang **WebP** phía trình duyệt cho nhẹ hơn, kèm thư viện chọn nhanh các ảnh nền đã lưu.
   - Chỉnh vị trí, kiểu phủ (`cover / contain / stretch`), độ mờ **Blur (0–24px)**, **Opacity**, lớp phủ tối/sáng, độ đục kính UI (`panelOpacity`, `sidebarOpacity`, `bubbleOpacity`, `agentCardOpacity`, `panelBlur`, `panelRadius`), và nút **Reset thông số** (giữ nguyên ảnh của bạn).
4. **Loader v6 & Hot-Reload tức thì:**
   - Hỗ trợ đầy đủ kiến trúc `WebContentsView` trên **Antigravity 2.40+** cùng thanh điều khiển cửa sổ Windows trong suốt chuẩn chỉnh (`titleBarOverlay` height `44px`), nạp CSS bất đồng bộ qua `fs.promises`.
   - Mọi thay đổi trong Web Studio đc hot-reload trực tiếp vào Antigravity ngay lập tức mà ko cần đóng app hay đóng gói lại `app.asar`.

## Hướng dẫn sử dụng nhanh (3 bước)

1. **Cài Loader (chỉ cần làm 1 lần, hoặc sau khi Antigravity tự update):**
   - Đóng Antigravity (hoặc chạy ở cửa sổ ngoài Antigravity) rồi click đúp **`Install-Loader.bat`**.
   - Script tự tạo bản sao lưu nguyên gốc `app.asar.agy-theme-backup` trước khi chèn bộ nạp CSS nhẹ `dist/_agy_theme_boot.js`.
2. **Mở lại Antigravity**, sau đó click đúp **`Start-ThemeStudio.bat`**.
   - Trình duyệt sẽ mở giao diện studio tại `http://127.0.0.1:18420/` kèm khung xem trước trực tiếp.
3. **Chọn Combo nhân vật / kéo thả ảnh & tinh chỉnh:**
   - Khi bật **Tự động áp dụng**, mọi thay đổi đc xuất ra `%LOCALAPPDATA%\Programs\Antigravity\resources\agy-theme-studio\theme.css` và tự động cập nhật sang Antigravity.

## Gỡ cài đặt & Khôi phục nguyên bản

- Click đúp **`Uninstall-Loader.bat`** (hoặc chạy `python -m core.patcher uninstall --kill-running` từ PowerShell ngoài) để khôi phục đúng file `app.asar` gốc và xóa thư mục `agy-theme-studio`.

## Lưu ý kỹ thuật & Kiểm thử

- Tool ko nhúng ảnh nền lớn vào biến CSS (`--*`) để tránh giới hạn cắt cụt ~2 MB của Chromium; toàn bộ ảnh đc nhúng trực tiếp vào `background-image` của selector đích, đồng thời giới hạn `backdrop-filter: blur` và tránh selector nặng `:has()`.
- Kiểm tra nhanh trạng thái loader bất kỳ lúc nào bằng lệnh:
  ```powershell
  python -m core.patcher status
  ```
- Chạy bộ **10** kiểm thử tự động:
  ```powershell
  python -m unittest discover -s tests -v
  ```
