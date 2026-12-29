# QuotaForge Desktop Frontend

React 18 + TypeScript + Vite + Tailwind CSS 的前端工作台，与 FastAPI 本地后端配套，并由 Tauri 2 封装为 Windows 桌面应用。

完整设计说明、页面清单、Tauri 打包步骤、验证记录与未完成清单见 [`../docs/FRONTEND-DESKTOP.md`](../docs/FRONTEND-DESKTOP.md)。

## 常用命令

```bash
npm install
npm run dev          # http://127.0.0.1:5173 ，代理 /api -> 127.0.0.1:8765
npm run typecheck    # tsc --noEmit
npm run build        # 类型检查 + Vite 生产构建到 dist/
npm test             # vitest（单元 / 组件）
npm run test:e2e     # Playwright（自行拉起隔离后端 8876 + Vite 5174）
node scripts/shots.mjs   # 对运行中的 8765/5173 生成 docs/screenshots
npm run desktop:build    # Tauri 2 构建（需先准备 Rust 与 backend sidecar）
```

## 桌面构建前置

1. 安装 Rust（含 `cargo`；Windows 推荐 MSVC 工具链）与 WebView2 Runtime。
2. 安装 PyInstaller：`.\.venv\Scripts\python.exe -m pip install pyinstaller`。
3. 在仓库根执行 `node scripts\build-sidecar.mjs`，生成 `src-tauri/binaries/quotaforge-backend-<triple>.exe`。
4. 回到 `frontend/` 执行 `npm run desktop:build`。

## 目录

```
src/
  components/     UI 原语、布局、检查器、事件渲染、对话框、命令面板
  lib/            API、类型、格式化、状态元数据、任务/图布局、全局 store、查询 hooks、桌面桥接
  pages/          九个核心页面
  styles/         tokens.css（设计变量）与 app.css（组件样式）
  test/           vitest 启动文件
e2e/              Playwright 端到端用例
src-tauri/        Tauri 2 Rust 外壳、权限、图标与配置
scripts/          shots.mjs（真实截图）、其它仓库级构建脚本位于 ../scripts
desktop/          PyInstaller 边车入口
```
