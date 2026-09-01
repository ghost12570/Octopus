# CDiskCleaner 详细清理指南

> 本文件为 CDiskCleaner 技能的子文档，按需读取，不自动注入。

## 1. 完整缓存路径列表

### 1.1 用户目录级（`C:\Users\<username>\`）

| 路径 | 说明 | 安全性 | 建议操作 |
|------|------|--------|----------|
| `AppData\Local\Temp` | Windows 及应用的临时文件 | ✅ 安全 | 关闭应用后清空 |
| `AppData\Local\CrashDumps` | 应用崩溃 .dmp 转储 | ✅ 安全 | 直接删除整个目录内容 |
| `AppData\Local\pip\cache` | Python pip 下载缓存 | ✅ 安全 | 清空或 `pip cache purge` |
| `AppData\Local\Microsoft\Windows\INetCache` | IE/Edge 网络缓存 | ✅ 安全 | 清空 |
| `AppData\Local\NuGet\Cache` | .NET NuGet 包缓存 | ✅ 安全 | 清空（重装时重新下载） |
| `AppData\Local\Yarn\Cache` | Yarn 包缓存 | ✅ 安全 | 清空 |
| `AppData\Local\npm-cache` | npm 包缓存 | ✅ 安全 | 清空 |
| `AppData\Local\npm-cache` | npm 包缓存 | ✅ 安全 | `npm cache clean --force` |
| `.vscode\extensions` | VSCode 已安装插件 | ⚠️ 需确认 | 卸载不用的插件 |
| `.vscode\extensions` 下各插件的 `node_modules` | 插件依赖 | ⚠️ 需确认 | 不用该插件时整个插件目录可删 |
| `.cursor` | Cursor IDE 本地数据 | ⚠️ 需确认 | 不用 Cursor 时整目录可删 |
| `.claude` | Claude 本地缓存 | ⚠️ 需确认 | 不用时可清理 |
| `.conda\pkgs` | Conda 包缓存 | ✅ 安全 | `conda clean --all` |
| `.cache\huggingface` | HuggingFace 模型缓存 | ⚠️ 需确认 | 模型文件较大，不用的可删 |
| `.modelscope` | ModelScope 模型缓存 | ⚠️ 需确认 | 同上 |
| `.ollama` | Ollama 本地模型 | ⚠️ 需确认 | 单个模型可达数 GB |
| `Downloads` | 用户下载 | ⚠️ 需确认 | 逐个检查，旧安装包可删 |
| `Desktop` | 桌面文件 | ⚠️ 需确认 | 归档到 D 盘或移动硬盘 |
| `taiji_build_logs*` | 构建日志 | ✅ 安全 | 过期日志可删 |
| `__pycache__` | Python 编译缓存 | ✅ 安全 | 可删 |

### 1.2 系统级（需管理员权限）

| 路径 | 说明 | 操作方式 |
|------|------|----------|
| `C:\Windows\Temp` | 系统临时文件 | 磁盘清理工具 |
| `C:\Windows\SoftwareDistribution\Download` | Windows Update 缓存 | 磁盘清理 / 停止 wuauserv 服务后清理 |
| `C:\Windows\Prefetch` | 预读取缓存 | 一般不建议手动删 |
| `C:\hiberfil.sys` | 休眠文件（数 GB） | `powercfg /h off`（关闭休眠后释放） |
| `C:\pagefile.sys` | 虚拟内存页面文件 | 不建议手动删，系统管理 |
| `C:\$Recycle.Bin` | 回收站 | 清空回收站 |

### 1.3 应用级（需逐个确认）

| 应用 | 缓存路径 | 说明 |
|------|----------|------|
| 微信 | `Documents\WeChat Files` | 聊天记录 + 文件，可迁移到 D 盘 |
| Teams | `AppData\Roaming\Microsoft\Teams` | 会议录制、附件缓存 |
| Chrome/Edge | `AppData\Local\<Browser>\User Data` | 浏览器 Profile + 缓存 |
| 钉钉 | `AppData\Roaming\DingTalk` | 聊天缓存 |
| JetBrains | `.cache\JetBrains` + `AppData\Roaming\JetBrains` | IDE 索引缓存 |

## 2. 清理策略

### 2.1 优先级排序
1. **临时文件 & 缓存**（Temp、CrashDumps、pip/npm/yarn cache）→ 释放快、风险最低
2. **桌面 & 下载归档** → 空间最大、需人工判断
3. **应用数据迁移**（微信/Teams/OneDrive）→ 释放多、操作稍复杂
4. **系统级**（休眠文件、Windows Update 缓存）→ 需管理员权限
5. **不再使用的开发工具缓存**（.conda、.vscode 插件、.cursor 等）

### 2.2 安全删除原则
- **永远先扫描 → 报告 → 用户确认 → 再执行**。
- 删除前如果不确定，优先移动到回收站而非直接 `shutil.rmtree`。
- 对正在运行的应用（如浏览器、IDE）的缓存目录，建议先关闭应用。
- 系统文件（`pagefile.sys`、`hiberfil.sys`、`C:\Windows`）不要手动操作，交给系统管理。

### 2.3 执行删除的 Python 模板
```python
import os, shutil

# 删除单个文件
def delete_file(path):
    if os.path.isfile(path):
        os.remove(path)
        return True
    return False

# 清空目录内容（保留目录本身）
def clear_dir(path):
    if not os.path.isdir(path):
        return
    for item in os.listdir(path):
        fp = os.path.join(path, item)
        try:
            if os.path.isfile(fp) or os.path.islink(fp):
                os.remove(fp)
            elif os.path.isdir(fp):
                shutil.rmtree(fp)
        except PermissionError:
            print(f"权限不足，跳过: {fp}")

# 删除整个目录
def remove_dir(path):
    if os.path.isdir(path):
        shutil.rmtree(path, onerror=lambda e: print(f"错误: {e}"))
```

## 3. 快速空间测算脚本

```python
import shutil, os

# 各分区空间
for drive in ["C:\\", "D:\\", "E:\\"]:
    try:
        u = shutil.disk_usage(drive)
        pct = u.used / u.total * 100
        print(f"{drive}: {u.total/1024**3:.1f} GB 总量, {u.used/1024**3:.1f} GB 已用 ({pct:.1f}%), {u.free/1024**3:.1f} GB 剩余")
    except OSError:
        pass

# 目录大小（限制深度防超时）
def dir_size_limited(path, max_depth=3):
    total = 0
    base = path.rstrip("\\/").count("\\")
    for root, dirs, files in os.walk(path):
        if (root.count("\\") - base) >= max_depth:
            del dirs[:]
        for f in files:
            fp = os.path.join(root, f)
            if not os.path.islink(fp):
                try:
                    total += os.path.getsize(fp)
                except OSError:
                    pass
    return total
```

## 4. 推荐辅助工具

| 工具 | 用途 | 获取方式 |
|------|------|----------|
| **WizTree** | 秒级全盘目录树大小扫描（MFT 直接读取） | 官网免费 |
| **TreeSize Free** | 同上，UI 更友好 | 官网免费 |
| **Windows 磁盘清理** | 系统级缓存清理 | 设置 → 存储 |
| **Windows 存储感知** | 自动清理临时文件 | 设置 → 存储 → 存储感知 |
| **OneDrive 释放空间** | 同步文件改在线链接 | OneDrive 右键 → 释放空间 |