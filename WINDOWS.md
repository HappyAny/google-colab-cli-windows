# Colab CLI Windows x64 便携版

这是基于 [Google 官方源码](https://github.com/googlecolab/google-colab-cli/tree/8ba63ff) 的社区移植版，保留 Apache 2.0 许可证。命令行程序在 Windows 本机运行，脚本默认在远端 Colab 环境运行。使用便携包无需安装 Python、Git 或 WSL。

便携包包含 Requests 的 SOCKS 代理支持。`colab install`、`colab auth` 和 `colab drivemount` 会返回内核的退出码。PowerShell 脚本可以用 `$LASTEXITCODE` 检查命令是否成功。

## 第一次使用

将 ZIP 完整解压到自己的文件夹，在该目录打开 PowerShell 或 CMD，依次执行下列命令。

~~~powershell
.\colab.exe --help
.\colab.exe version
.\colab.exe sessions
~~~

首次登录时，打开终端显示的 Google 授权网址。在浏览器确认账号和权限后，只把授权码粘贴回本机终端。不要把授权码发给别人。正常情况下，凭据保存在 Windows 凭据管理器。退出登录用 `.\colab.exe logout`。`colab auth` 用于云端虚拟机内的 Google Cloud 授权。

## 切换 Google 账号

多账号管理是本移植版增加的功能。登录使用 Google OAuth。以下示例假设你已经把 `colab.exe` 的目录加入 PATH。

**新账号**可以直接登录，别名可选。

~~~powershell
colab account add
colab account list
~~~

`colab account login` 和不带参数的 `colab account add` 效果相同。打开终端给出的链接，选择 Google 账号并授权。把授权码粘贴回本机终端。CLI 读取 Google 已验证的邮箱，保存登录并选中该账号。再次登录同一 Google 账号时，CLI 复用已关联的配置。即使邮箱更改，原有别名、会话和历史也会保留。

**旧版已登录的账号**请先执行一次 `colab account sync default` 或 `colab account sync work`，把邮箱关联到原有配置。省略名称会同步当前账号。同步优先复用现有登录，必要时提示重新授权。同步不改变当前选择。请在旧配置上同步，避免把同一账号添加到另一份配置。

| 操作 | 命令 |
|---|---|
| 查看邮箱和别名，星号标记当前选择 | `colab account list` |
| 显示当前邮箱，未关联时显示本地名称 | `colab account current` |
| 用邮箱切换 | `colab account switch me@example.com` |
| 给已登录的账号添加别名 | `colab account alias me@example.com work` |
| 用别名切换 | `colab account switch work` |
| 切回原账号 | `colab account switch default` |
| 仅本次使用另一个邮箱 | `colab --account me@example.com sessions` |
| 仅退出指定账号的本地登录 | `colab --account work logout` |

把 `me@example.com` 换成列表中的邮箱。用 `colab account add work` 仍可先离线创建并选中别名，再用 `colab sessions` 登录。别名由 1 至 48 个英文字母、汉字、数字、下划线或连字符组成，以字母、汉字或数字开头。邮箱和别名均不区分英文大小写。

查看列表、显示当前选择、设置别名和切换账号都能离线完成。列表展示本地保存的身份，退出登录后仍保留邮箱和别名。重新授权时请选回同一 Google 账号。切换只影响之后启动的命令，同一配置目录下的其他终端也会沿用这项选择。脚本可把 `--account 邮箱或别名` 放在子命令前。切换不会停止云端运行时，旧会话可能继续计费。

一个账号的邮箱和别名共用同一条系统凭据和同一份会话、设置、日志及历史。不同账号各自隔离。配置根目录的 `accounts.json` 保存当前选择、邮箱、Google 账号 ID、别名和本地标识，不含 OAuth 令牌。请妥善保管此文件。原账号沿用原目录，其他账号使用 `accounts\<标识>`。若自行指定 `--config`，请给各账号使用不同的外部会话文件。若要使用系统 ADC，请执行 `colab --account default --auth adc sessions`。

## 执行 Python 和笔记本

`sessions` 只查询会话。下列命令会申请云端 CPU 资源，可能占用配额。请选用没有被其他会话使用的名称。

~~~powershell
.\colab.exe new -s win-demo
if ($LASTEXITCODE -ne 0) { throw '会话创建失败' }
try {
    'print(6 * 7)' | .\colab.exe exec -s win-demo
    .\colab.exe exec -s win-demo -f '.\实验 1.ipynb'
} finally {
    .\colab.exe stop -s win-demo
}
.\colab.exe sessions
~~~

把示例中的文件名换成本地文件。笔记本输出保存在同目录的 `实验 1_output.ipynb`。单个脚本可用 `.\colab.exe run '.\训练.py'`，默认在运行结束后尝试释放会话。中断后请用 `sessions` 核对，用 `stop -s 名称` 释放自己创建的会话。上传和下载的远端路径使用正斜杠，例如 `content/input.csv`。

## Windows 注意事项

- 保留 `colab.exe` 旁的 `runtime` 目录。需要 SSH 时请确保系统可调用 OpenSSH 客户端及 `ssh-keygen`。
- 脚本和笔记本请保存为 UTF-8，可以带 BOM。中文管道推荐 PowerShell 7。Windows PowerShell 5.1 可先执行 `$OutputEncoding = [System.Text.UTF8Encoding]::new($false)`，也可用 `-f` 传文件。
- 新配置默认使用 `%LOCALAPPDATA%\colab-cli`，已有 `%USERPROFILE%\.config\colab-cli` 目录会继续使用。设置 `COLAB_CLI_HOME` 可以指定专用目录。`--config` 只改会话文件位置。
- 如果无法创建默认目录，便携版会尝试在程序旁创建 `data`。会话文件和历史中可能包含临时凭据、代码和输出。请使用个人可写目录，勿分享运行后的整个文件夹。备份时请保护这些文件。
- 更新便携版请解压新包并保留旧目录直到确认会话已经释放。内置 `update --install` 不支持便携版。程序没有修改系统 PATH。

## 启动速度

直接执行 `colab version` 时，启动器会打印构建时从 wheel 读取的版本号。`colab --help` 和 `colab exec --help` 等直接帮助请求不检查更新。登录、Jupyter 和笔记本组件按需加载。

便携版自带预编译的 Python 模块。请保留 `runtime\startup.zip` 和 `__pycache__` 目录。解释器直接使用随包提供的字节码，手动修改包内的 `.py` 文件可能不会生效。若要修改源码，请重新构建并解压到新目录。

在源码仓库根目录，用下列命令对比两个已解压版本。把参数替换为实际路径。每条命令预热一次，再交替启动五轮，结果以毫秒为单位。测试使用临时配置，关闭自动更新，不申请云端资源。

~~~powershell
uv run python integration/windows_native/benchmark_startup.py 'C:\old\colab.exe' 'C:\new\colab.exe'
~~~

## 从源码构建

在 Windows x64 上，从仓库根目录运行以下命令。首次构建需要安装 uv 并联网。构建脚本会下载独立的 CPython，按 `uv.lock` 安装运行依赖，再从带空格的中文路径解压并测试。

~~~powershell
uv sync --locked
uv run pytest tests -q
uv run python tools/build_windows.py
~~~

`dist` 目录包含 ZIP、Python wheel 和 `SHA256SUMS.txt`。可用 `Get-FileHash .\dist\colab-windows-x64.zip -Algorithm SHA256` 核对 ZIP。仅安装 wheel 需要另备 Python 3.12 或以上版本及运行依赖。

## 本地验证

用下面的命令在本机临时启动独立的 Jupyter Server 和 IPython 内核。该验证仅使用回环地址，不申请 Google 运行时。将路径换成解压后的程序路径。

~~~powershell
uv run --no-project --python 3.12 --with jupyter-server==2.21.2 --with ipykernel==7.4.0 python integration/windows_native/test_local.py .\dist\colab-windows-x64\colab.exe
~~~

此测试将 `/content` 映射到临时目录，并模拟 Colab 的代理令牌参数。真实 Google 登录、云端资源分配、Drive 授权和远端 SSH 需要账号及相应权限。
