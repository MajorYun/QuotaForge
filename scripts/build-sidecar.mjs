#!/usr/bin/env node
/**
 * Build the frozen local backend sidecar for the Tauri desktop shell.
 *
 * Requirements:
 *   - .venv (or QF_PYTHON) with backend dependencies and PyInstaller: pip install pyinstaller
 *   - rustc on PATH (used only to read the target triple; a standard rustup install is fine)
 *
 * Output: frontend/src-tauri/binaries/quotaforge-backend-<target-triple>[.exe]
 */
import { spawnSync } from 'node:child_process'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const isWin = process.platform === 'win32'
const venvPython = path.join(root, '.venv', 'Scripts', isWin ? 'python.exe' : 'python')
const python = process.env.QF_PYTHON || (fs.existsSync(venvPython) ? venvPython : isWin ? 'python' : 'python3')

function run(command, args, options = {}) {
  const result = spawnSync(command, args, { stdio: 'inherit', ...options })
  if (result.error) throw result.error
  if (result.status !== 0) process.exit(result.status ?? 1)
}

let triple = process.env.QF_TARGET_TRIPLE || ''
if (!triple) {
  const rustc = spawnSync('rustc', ['-vV'], { encoding: 'utf8' })
  if (rustc.status === 0) {
    triple = /host:\s*(\S+)/.exec(rustc.stdout)?.[1] || ''
  }
  if (!triple) {
    triple = isWin ? 'x86_64-pc-windows-msvc' : `${process.arch === 'arm64' ? 'aarch64' : 'x86_64'}-${process.platform === 'darwin' ? 'apple-darwin' : 'unknown-linux-gnu'}`
    console.warn(`rustc not found on PATH; assuming target triple ${triple}. Set QF_TARGET_TRIPLE to override.`)
  }
}

const check = spawnSync(python, ['-m', 'PyInstaller', '--version'], { encoding: 'utf8' })
if (check.status !== 0) {
  console.error('PyInstaller is not installed for this Python. Run: pip install pyinstaller')
  process.exit(1)
}

// Build from an ASCII-only staging directory in the OS temp folder. MinGW/PyInstaller handle
// non-ASCII repository paths inconsistently, so this keeps the build reproducible everywhere.
const stamp = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`
const staging = path.join(os.tmpdir(), `quotaforge-sidecar-${stamp}`)
const backendStage = path.join(staging, 'backend')
fs.mkdirSync(backendStage, { recursive: true })
fs.cpSync(path.join(root, 'backend', 'app'), path.join(backendStage, 'app'), {
  recursive: true,
  filter: (src) => !src.includes('__pycache__') && !src.endsWith('.pyc'),
})
fs.cpSync(path.join(root, 'backend', 'alembic'), path.join(backendStage, 'alembic'), {
  recursive: true,
  filter: (src) => !src.includes('__pycache__') && !src.endsWith('.pyc'),
})
fs.copyFileSync(path.join(root, 'backend', 'alembic.ini'), path.join(backendStage, 'alembic.ini'))
const entry = path.join(staging, 'desktop-entry.py')
fs.copyFileSync(path.join(root, 'frontend', 'desktop', 'backend_entry.py'), entry)

const outDir = path.join(staging, 'out')
const args = [
  '-m', 'PyInstaller',
  '--noconfirm', '--clean', '--onefile',
  '--name', 'quotaforge-backend',
  '--distpath', outDir,
  '--workpath', path.join(staging, 'work'),
  '--specpath', path.join(staging, 'spec'),
  '--paths', backendStage,
  '--collect-submodules', 'app',
  '--collect-all', 'uvicorn',
  '--collect-all', 'keyring',
  '--collect-all', 'cryptography',
  '--collect-all', 'aiosqlite',
  '--collect-all', 'websockets',
  '--collect-all', 'wsproto',
  '--collect-all', 'httptools',
  // pywinpty (PTY backend for the interactive workbench terminal on Windows; posix-pty is
  // pure Python and needs nothing extra). --collect-all keeps its DLLs/helpers together.
  '--collect-all', 'winpty',
  '--collect-all', 'pywinpty',
  '--add-data', `${path.join(backendStage, 'alembic.ini')}${path.delimiter}.`,
  '--add-data', `${path.join(backendStage, 'alembic')}${path.delimiter}alembic`,
  '--hidden-import', 'aiosqlite',
  '--hidden-import', 'wsproto',
  '--hidden-import', 'httptools',
  '--hidden-import', 'greenlet',
  '--hidden-import', 'sqlalchemy.dialects.sqlite.aiosqlite',
  '--hidden-import', 'alembic.ddl.sqlite',
  entry,
]
console.log(`Building backend sidecar (${triple}) from ${staging} ...`)
run(python, args, { cwd: staging })

const built = path.join(outDir, isWin ? 'quotaforge-backend.exe' : 'quotaforge-backend')
const targetDir = path.join(root, 'frontend', 'src-tauri', 'binaries')
fs.mkdirSync(targetDir, { recursive: true })
const target = path.join(targetDir, `quotaforge-backend-${triple}${isWin ? '.exe' : ''}`)
fs.copyFileSync(built, target)
if (!isWin) fs.chmodSync(target, 0o755)
const size = (fs.statSync(target).size / 1024 / 1024).toFixed(1)
console.log(`Sidecar ready: ${path.relative(root, target)} (${size} MB)`)
