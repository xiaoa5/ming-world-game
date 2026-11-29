# Ming World Game

[中文](#中文) · [English](#english)

## 中文

Ming World Game 是一款以晚明为背景的单机回合制历史模拟游戏。你在朝廷执政，每月拟旨、调度军队、处理财政与民生，在关键历史事件中作出抉择。月结奏报会记录旨意的执行结果与局势变化。

首次开局以崇祯初政三年为目标，到第 36 回合时结算章节，也可以继续长局。游戏界面为简体中文。默认离线运行，AI 问策可按需启用。

### 本地运行

从 Python 3.11 开始，在终端运行以下命令，再打开 Streamlit 给出的本机地址。

```sh
git clone https://github.com/xiaoa5/ming-world-game.git
cd ming-world-game
python -m pip install -e ".[ui]"
python -m streamlit run app_player.py --server.address=127.0.0.1
```

### 第一次怎么玩

1. 打开「新开一局」，选择默认的 **Balanced Base** 开局。先看看战略地图、国库和初始奏报。
2. 在地图或拟旨区选择目标，把君令加入「本月旨意」。点击「执行本月」推进一回合，再打开「查看月结」。没有排入旨意时，也可以选择「空过本月」。
3. 在左侧「存档 · Save / Load」里选择槽位，点击「保存当前局」。恢复进度时先预览，再勾选确认并点击「确认读档」。

### 可选的 AI 问策

- **自带模型端点**。在「AI 与模型设置」中填写 OpenAI 兼容端点、模型名，以及服务方要求的 API 密钥。
- **Windows 上的 ChatGPT 套餐**。符合条件的账号可为个人非商业本地试玩启用此选项。先安装 Git 和 Node.js 22.12 或更新版本，在项目目录运行下面的命令，然后重新启动游戏。

```powershell
powershell -NoProfile -ExecutionPolicy RemoteSigned -File tools/chatgpt/install.ps1
```

在左侧展开「ChatGPT 套餐」，点 **Continue with ChatGPT** 完成授权，再点「本局启用 AI 官员」。已有授权时，可以点「查看已授权模型」代替再次登录，再为本局启用。优先使用 Luna，也可以选套餐提供的 Terra。主动问策时，问题和相关局势会发给所选模型服务，月度旨意仍由玩家提交。

### 许可证

游戏源码采用 [MIT 许可证](LICENSE)。可选的 ChatGPT 登录组件遵循独立的 [DevKit 非商业许可证](https://github.com/openai/sign-in-with-chatgpt-devkit/blob/0a36fefeb913055c8c7a1a29b63d82b96b2e841a/LICENSE)。

## English

Ming World Game is a single-player, turn-based simulation of late Ming governance. Run the court one month at a time. Issue orders, manage treasury and troop pay, respond to local crises, and make choices at key historical events. The end-of-turn report shows which orders took effect and how the situation changed.

The opening chapter follows Chongzhen's early reign and concludes at turn 36. You can continue the campaign after the chapter ends. The game interface is in Simplified Chinese. The game starts offline, with optional AI advice.

### Run locally

Use Python 3.11. Run these commands in a terminal, then open the local address shown by Streamlit.

```sh
git clone https://github.com/xiaoa5/ming-world-game.git
cd ming-world-game
python -m pip install -e ".[ui]"
python -m streamlit run app_player.py --server.address=127.0.0.1
```

### Your first turn

1. Open **新开一局** (New Game) and choose the default **Balanced Base** scenario. Check the map, treasury, and first reports.
2. Select a target on the map or in the order panel and add an order to **本月旨意** (This Month's Orders). Click **执行本月** (Execute This Month) to advance, then **查看月结** (View Monthly Report) to see what happened. **空过本月** (Skip This Month) advances a turn with an empty queue.
3. Open **存档 · Save / Load** in the sidebar. Select a slot and click **保存当前局** (Save Current Game). To resume a save, preview it, check the confirmation box, then click **确认读档** (Confirm Load).

### Optional AI advice

- **Bring your own model endpoint.** In **AI 与模型设置** (AI and Model Settings), enter your OpenAI-compatible endpoint, model name, and an API key if your provider requires one.
- **ChatGPT plan on Windows.** An eligible account can enable this option for personal, noncommercial local play. Install Git and Node.js 22.12 or later, run the following command from the project directory, and restart the game.

```powershell
powershell -NoProfile -ExecutionPolicy RemoteSigned -File tools/chatgpt/install.ps1
```

In the sidebar, open **ChatGPT 套餐** (ChatGPT Plan), choose **Continue with ChatGPT** to authorize, then click **本局启用 AI 官员** (Enable AI Officials for This Session). If you've already authorized the game, select **查看已授权模型** (View Authorized Models) to skip signing in again, then enable AI officials for the session. Luna is preferred, with Terra available if your plan offers it. Asking for advice sends your question and relevant game context to the selected provider. You submit the monthly orders.

### License

The game's source code is available under the [MIT License](LICENSE). The optional ChatGPT sign-in component follows the separate [DevKit Noncommercial License](https://github.com/openai/sign-in-with-chatgpt-devkit/blob/0a36fefeb913055c8c7a1a29b63d82b96b2e841a/LICENSE).
