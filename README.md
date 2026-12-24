# apple-music-folder-sync

> Sync local or cloud-drive MP3 folders into macOS Apple Music playlists by subfolder, with automatic album cover lookup/embedding and broken-artwork repair. Add-only by design.
>
> **把本地或云盘文件夹里的 MP3 按子目录自动同步到 macOS Apple Music 歌单，并自动补全缺失高清封面。只增不删，兼容网盘挂载目录。**

---

## 解决什么痛点

很多人习惯把收藏的 MP3 按文件夹分类放在本地目录或各类网盘挂载盘里，但每次拖进苹果音乐都要手动建歌单、查重、找封面，还经常遇到“文件里明明有封面，导进 Apple Music 却不显示”的怪毛病。

这个小工具专门解决这件事：
- 扫描指定目录及其所有子目录里的 `.mp3`；
- 按一级子目录自动创建并加入对应播放列表（默认 `本地同步·<子目录名>` + 总歌单 `本地同步·全部`）；
- 没有内嵌封面时自动尝试从网易云音乐 / iTunes 匹配高清封面并写入；
- 自动避开苹果音乐封面显示异常和云盘挂载目录状态错位两个常见坑；
- **只增不删**：文件夹里删了歌，Apple Music 里不会自动删，避免误伤资料库。

---

## 3 分钟上手

### 环境要求
- macOS + 系统「音乐（Music）」App（执行 `sync` 前先打开「音乐」App）
- Python 3（macOS 自带即可）
- 可选：`ffmpeg` / `ffprobe`（用于检测与写入封面；若暂不安装，可加 `--no-cover` 参数直接同步）

```bash
# 安装 ffmpeg（推荐，支持自动补封面）
brew install ffmpeg

# 下载脚本
curl -fsSLO https://raw.githubusercontent.com/JokesLin/apple-music-folder-sync/main/apple-music-folder-sync.py
chmod +x apple-music-folder-sync.py

# 1. 先查看目录里有哪些待同步歌曲
python3 apple-music-folder-sync.py --root ~/Music/SyncInbox status

# 2. 预览（只看不加）
python3 apple-music-folder-sync.py --root ~/Music/SyncInbox sync --dry-run

# 3. 正式同步（首次运行 macOS 会弹“允许控制音乐 App”授权，点允许即可）
python3 apple-music-folder-sync.py --root ~/Music/SyncInbox sync
```

不传任何命令参数运行，会进入交互菜单（把脚本改名为 `.command` 还可以双击打开）：

```bash
python3 apple-music-folder-sync.py --root ~/Music/SyncInbox
```

---

## 文件夹与歌单映射规则

假设 `--root ~/Music/SyncInbox`：

```text
~/Music/SyncInbox/
├── 轻音乐/
│   └── track1.mp3      → 加入「本地同步·轻音乐」与「本地同步·全部」
├── 怀旧金曲/
│   └── track2.mp3      → 加入「本地同步·怀旧金曲」与「本地同步·全部」
└── track3.mp3          → 直接放根目录，仅加入「本地同步·全部」
```

---

## 底层顺手修掉的 2 个 macOS 常见坑

1. **导入后封面不显示（`kind != 0` 异常）**：部分 MP3 首次导入 Apple Music 后，artwork 的 `kind` 会异常导致列表空白。脚本导入后会自动检查，发现异常自动删掉重加一次。
2. **云盘挂载目录（FileProvider）写封面后状态错位**：直接用临时文件覆盖原文件会换掉 inode 与扩展属性，容易让云盘同步卡死。脚本使用 `ffmpeg -c copy` 生成校验通过后，**原地写回字节**并刷新同步状态记录。

---

## 常用参数与环境变量

| 参数 / 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `--root PATH` / `MUSICSYNC_ROOT` | `~/Music/SyncInbox` | 要扫描的本地或网盘 MP3 根目录 |
| `--prefix TEXT` / `MUSICSYNC_PREFIX` | `本地同步·` | 子目录歌单前缀 |
| `--all-playlist TEXT` / `MUSICSYNC_ALL_PLAYLIST` | `<prefix>全部` | 总歌单名称 |
| `--state-dir PATH` / `MUSICSYNC_STATE` | `~/.local/share/apple-music-folder-sync` | 同步记录与日志目录 |
| `--dry-run` | 关闭 | 仅预览待同步文件，不修改音乐库和封面 |
| `--no-cover` | 关闭 | 跳过封面联网查询与嵌入（无需 `ffmpeg`） |

---

## 说明与限制

- 仅支持 macOS（依赖 Apple Music 的 AppleScript 接口），会动态识别系统启动卷名，不再写死 `Macintosh HD:`。
- 封面补全优先查询网易云音乐公开搜索接口，未命中时回退 iTunes Search API；若歌曲缺少标题标签或网络不可达，仍会照常加入资料库并提示。
- 本脚本借助 AI 协作编写与整理，经 macOS 真机实测；纯标准库实现，无额外 Python 依赖。
- 本地运行测试：`python3 -m unittest discover -s tests -v`（测试在临时目录运行，不会动你的音乐库）。

## License

[MIT](./LICENSE) © 2026 JokesLin
