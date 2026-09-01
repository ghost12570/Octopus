# Gerrit 极速单点 Fetch 算法与工程实践指南

本子文档详尽介绍了如何在 **Windows** 环境下，通过 Python 脚本轻量化拉取并分析 Gerrit 上的某笔提交变动。无需克隆数 GB 大仓库，秒级分析任意 patchset。

---

## 1. 核心极速 Fetch 算法

当我们需要获取某一笔变更的 diff 时，最快的方法是：
1. 本地建立一个新的临时空 git 仓库：
   ```bash
   git init temp_repo
   ```
2. Gerrit 的特殊 ref 指向特定 patchset。假设：
   - Change 编号为 `1242968`（其后两位数字为 `68`）
   - 目标 Patchset 为 `1`
   - 项目名称为 `projects/taiji/cnconv/config/autosar/bsp-tc377tp/startup`
   
   对应的 Gerrit 特殊 ref 为：`refs/changes/68/1242968/1`
3. 仅仅 fetch 这一条引用，深度设为 `1`：
   ```bash
   git fetch --depth=1 ssh://hyg2szh@rbcm-gerrit.de.bosch.com:29418/projects/taiji/cnconv/config/autosar/bsp-tc377tp/startup refs/changes/68/1242968/1
   ```
   这通常在 0.5 ~ 2 秒内完成，只下载发生改变的元数据和最少的文件对象。
4. 获取本地分析内容：
   ```bash
   git show FETCH_HEAD
   # 或者
   git diff FETCH_HEAD^ FETCH_HEAD
   ```

---

## 2. 完整 Python 实现代码示例

在 `python_exec` 里，可以用以下高度健壮的代码安全地读取并自动处理 Windows 独占锁异常：

```python
import os
import stat
import shutil
import subprocess
import gc

def fetch_and_get_diff(project_path, change_num, patchset_num=1):
    # 1. 构造临时目录
    temp_dir = "temp_git_fetch_analysis"
    if os.path.exists(temp_dir):
        # 先行处理残留的锁定文件
        remove_readonly_dir(temp_dir)
        
    os.makedirs(temp_dir)
    
    try:
        # 2. 初始化空 Git 仓库
        subprocess.run(["git", "init"], cwd=temp_dir, check=True, capture_output=True)
        
        # 3. 构造 Ref 和 SSH 仓库 URL
        # 注意: Gerrit 默认 SSH 端口通常是 29418
        change_suffix = str(change_num)[-2:] if len(str(change_num)) >= 2 else f"{change_num:02d}"
        gerrit_ref = f"refs/changes/{change_suffix}/{change_num}/{patchset_num}"
        gerrit_ssh_url = f"ssh://hyg2szh@rbcm-gerrit.de.bosch.com:29418/{project_path}"
        
        print(f"正在 Fetch 引用 {gerrit_ref}...")
        
        # 4. 执行轻量 Fetch
        fetch_res = subprocess.run([
            "git", "fetch", "--depth=1", gerrit_ssh_url, gerrit_ref
        ], cwd=temp_dir, capture_output=True, text=True, timeout=15)
        
        if fetch_res.returncode != 0:
            raise RuntimeError(f"Fetch 失败: {fetch_res.stderr}")
            
        # 5. 读取 Diff
        diff_res = subprocess.run([
            "git", "show", "FETCH_HEAD"
        ], cwd=temp_dir, capture_output=True, text=True, encoding="utf-8", errors="replace")
        
        return diff_res.stdout
        
    finally:
        # 6. 安全清理 (必须回收 gc 以防 Windows 把文件句柄锁死)
        gc.collect()
        remove_readonly_dir(temp_dir)

def remove_readonly_dir(path):
    """
    由于 Windows 对 .git/objects 等部分内部数据库文件加了只读保护或写锁，
    直接 shutil.rmtree 往往抛出 PermissionError [WinError 5] Access is denied。
    此辅助方法可以安全解除只读标记并彻底删除该文件夹。
    """
    def onerror(func, path, exc_info):
        # 取消只读属性并重试
        os.chmod(path, stat.S_IWRITE)
        func(path)
        
    if os.path.exists(path):
        try:
            shutil.rmtree(path, onerror=onerror)
        except Exception as e:
            print(f"清理临时目录 {path} 失败: {e}")
```

---

## 3. 常见报错排查 (Troubleshooting)

### 3.1 `PermissionError: [WinError 5] Access is denied`
- **成因**：Windows 下运行 `git fetch` 会生成一些带 `readonly` 标志的底层打包文件。直接用 `shutil.rmtree` 删除会权限不足。
- **解法**：如上方代码所示，传入 `onerror` 回调，在异常发生时利用 `os.chmod(path, stat.S_IWRITE)` 解除写保护后再删除。同时，在调用删除前执行 `gc.collect()` 确保文件句柄没有被 python 垃圾回收机制吊住。

### 3.2 `PermissionError: [WinError 32] 另一个程序正在使用此文件`
- **成因**：可能在 Python 中持有该临时目录下某些文件的句柄（如未关闭的 `open`、流），或者是由于子进程 `git` 还没被彻底销毁。
- **解法**：确保 `subprocess.run` 彻底执行完毕，在 `finally` 块里先调用 `gc.collect()` 释放可能吊住的引用，再执行 `remove_readonly_dir`。

### 3.3 `Host key verification failed` 或 `Permission denied (publickey)`
- **成因**：这说明当前环境下的 SSH 客户端无法验证 `rbcm-gerrit.de.bosch.com` 的证书，或者没有找到匹配的私钥。
- **解法**：
  1. 检查 `C:\Users\<您的工号>\.ssh\` 下是否存在有效私钥（如 `id_ed25519` 或 `id_rsa`）。
  2. 在命令行中先通过 `ssh -p 29418 <您的工号>@rbcm-gerrit.de.bosch.com` 进行一次握手并把服务器指纹添加进 `known_hosts`。