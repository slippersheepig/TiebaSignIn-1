<div align="center">

# 贴吧自动签到助手

<p>基于百度贴吧移动端协议与 GitHub Actions 的无人值守每日签到工具</p>

<p>
  <img alt="Python 3.11+" src="https://img.shields.io/badge/Python-3.11%2B-2563EB?style=flat-square&logo=python&logoColor=white">
  <img alt="GitHub Actions" src="https://img.shields.io/badge/GitHub_Actions-Automated-0F766E?style=flat-square&logo=githubactions&logoColor=white">
  <img alt="Privacy Protected" src="https://img.shields.io/badge/Privacy-吧名默认脱敏-059669?style=flat-square&logo=shield&logoColor=white">
  <img alt="License MIT" src="https://img.shields.io/badge/License-MIT-4F46E5?style=flat-square">
</p>

</div>

---

## 功能特性

- **移动端高经验签到**：优先采用贴吧移动端接口获取更高签到经验，针对改名贴吧与 `340006` 异常自动核对最新吧名并回退新版客户端接口重试。
- **公开仓库隐私保护**：默认隐藏运行日志与 GitHub Actions 面板中的所有具体贴吧名称及 `fid`，避免公开 Fork 仓库泄露个人关注的贴吧隐私。
- **防漏签与准点调度**：内置错峰双窗口与北京时间同日去重机制（彻底解决高峰期排队超时漏签问题），同时原生支持 `repository_dispatch` / `workflow_dispatch` 外部精准定时触发。
- **多渠道汇总展示**：自动生成 GitHub Actions 可视化汇总表格，并支持通过企业微信群机器人推送状态卡片。
- **自动保活**：内置 `gh-workflow-keepalive`，无需产生无意义的空提交即可防止公开仓库超过 60 天未活跃被停用定时任务。

---

## 快速配置

### 1. Fork 本仓库并检查权限

1. 点击右上角 **Fork** 将仓库复制到你的账号下。
2. 进入仓库 `Settings -> Actions -> General`，确认 Actions 处于启用状态（工作流已在脚本内声明最小化 `actions: write` 权限，无需修改全局读写设置）。
3. 进入仓库顶部 **Actions** 标签页，若提示工作流默认禁用，点击绿色按钮启用 Workflows：

![](./assets/开启actions.gif)

### 2. 获取贴吧 `BDUSS`（及可选 `STOKEN`）

在浏览器登录[百度贴吧网页版](https://tieba.baidu.com/)，按 `F12` 打开开发者工具，在 `Application (应用程序) -> Cookies -> https://tieba.baidu.com` 中找到 `BDUSS`（建议同时记录 `STOKEN`），复制其 `Value` 值：

![](./assets/获取BDUSS.gif)

### 3. 配置仓库 Secrets

进入仓库 `Settings -> Secrets and variables -> Actions -> New repository secret`，按需添加以下密钥：

| Secret 名称 | 是否必填 | 说明 |
| :--- | :---: | :--- |
| `BDUSS` | **必填** | 百度账号核心登录凭证 |
| `STOKEN` | 可选 | 贴吧辅助鉴权 Cookie，配置后可提升新版接口兼容性 |
| `WECHAT_WEBHOOK_KEY` | 可选 | 企业微信群机器人 Webhook 地址中 `key=` 后面的密钥 |

![](./assets/添加BDUSS.gif)

### 4. 手动触发首次测试

配置完成后无需修改任何代码文件：

1. 打开仓库顶部的 **Actions** 页面，在左侧选择 **Daily Tieba Sign-In**。
2. 点击右侧 **Run workflow** 按钮即可立即运行测试并查看汇总卡片。

---

## 定时任务延迟说明与精准准点方案

### 为什么 GitHub Actions 原生 `schedule` 会延迟数小时？

GitHub 官方文档明确指出 `on: schedule` 采用共享队列的 **Best-Effort（尽力而为）** 调度策略，且公开的 Fork 仓库在免费队列中优先级最低。若设置在整点/半点或北美白天高峰期（如 UTC `22:30`），任务往往会排队 4～12 小时甚至因超时被直接丢弃。

### 方案一：开箱即用（内置双窗口错峰 + 同日去重）

本仓库 `.github/workflows/tieba.yml` 已默认内置两道保障，无需任何额外配置即可稳定每日签到：

1. **主窗口（北京时间 `06:17`）+ 低谷兜底窗口（北京时间 `11:23`）**：避开 `:00` / `:30` 拥堵分钟；即使早间任务因 GitHub 队列拥堵被丢弃，午间全球负载低谷窗口也会自动补签。
2. **同日成功去重**：每次定时触发前自动通过 GitHub API 检查北京时间当日是否已有成功记录——若早间任务已成功完成，兜底窗口会在 **1 秒内自动跳过**，绝不重复请求贴吧接口或重复发送企业微信通知。

### 方案二：秒级准点运行（推荐对准时有严格要求的用户）

虽然 GitHub 内部的 `schedule` 队列会排队延迟，但通过 API 触发 `repository_dispatch` 或 `workflow_dispatch` **完全不经过定时慢速队列，收到请求后约 3～5 秒即可准时启动**。你可以使用任意免费外部定时服务（如 [cron-job.org](https://cron-job.org/)）：

1. **生成细粒度 Token**：进入 GitHub 右上角头像 `Settings -> Developer settings -> Personal access tokens -> Fine-grained tokens -> Generate new token`：
   - **Repository access**：选择 `Only select repositories` 并勾选你的签到仓库。
   - **Repository permissions**：将 **Actions** 或 **Contents** 设为 `Read and write`（使用 `dispatches` 接口需 `Contents: Read and write`；使用 `workflow_dispatch` 接口只需 `Actions: Read and write`）。
2. **在 cron-job.org 创建免费定时任务**：
   - **URL**（触发 `workflow_dispatch`）：
     ```text
     https://api.github.com/repos/<你的用户名>/<你的仓库名>/actions/workflows/tieba.yml/dispatches
     ```
   - **Execution schedule**：时区选择 `Asia/Shanghai`，时间设为每天 `06:30`。
   - **Request method**：`POST`
   - **Headers**（在高级设置中添加）：
     - `Accept`: `application/vnd.github+json`
     - `Authorization`: `Bearer <你的_Fine_Grained_Token>`
     - `Content-Type`: `application/json`
   - **Request body**：
     ```json
     {"ref": "master"}
     ```
3. **无需删改 `tieba.yml`**：当外部定时器在 `06:30` 准时跑完签到后，仓库内置的 `schedule` 任务在当天稍后唤醒时会自动识别到今日已成功并静默跳过，同时继续为你维持 60 天自动保活。

---

## 本地运行与调试

```bash
# 安装依赖
pip install -r requirements.txt

# 默认运行（自动隐藏贴吧名称，读取环境变量 BDUSS）
python run.py --bduss "你的_BDUSS"

# 本地排查问题时显示具体贴吧名称
python run.py --bduss "你的_BDUSS" --show-names
```

---

## 许可证

本项目基于 [MIT License](./LICENSE) 开源。
