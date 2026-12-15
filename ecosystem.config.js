const path = require("path");

const root = __dirname;
const python = process.env.PYTHON || (process.platform === "win32"
  ? path.join(root, "py-env", "Scripts", "python.exe")
  : path.join(root, ".venv", "bin", "python"));
const pm2Home = process.env.PM2_HOME || path.join(
  process.env.HOME || process.env.USERPROFILE || root,
  ".pm2",
);
const pm2Logs = path.join(pm2Home, "logs");

module.exports = {
  apps: [
    {
      name: "trading-api",
      cwd: root,
      script: "run_server.py",
      interpreter: python,
      exec_mode: "fork",
      instances: 1,
      autorestart: true,
      watch: false,
      kill_timeout: 30000,
      out_file: path.join(pm2Logs, "trading-api-out.log"),
      error_file: path.join(pm2Logs, "trading-api-error.log"),
      merge_logs: false,
      env_production: {
        APP_ENV: "production",
        DEBUG: "false",
        DB_POOL_SIZE: "4",
        DB_MAX_OVERFLOW: "2",
      },
    },
    {
      name: "trading-scheduler",
      cwd: root,
      script: "app.core.scheduler",
      interpreter: python,
      interpreter_args: "-m",
      exec_mode: "fork",
      instances: 1,
      autorestart: true,
      watch: false,
      kill_timeout: 60000,
      out_file: path.join(pm2Logs, "trading-scheduler-out.log"),
      error_file: path.join(pm2Logs, "trading-scheduler-error.log"),
      merge_logs: false,
      env_production: {
        APP_ENV: "production",
        DEBUG: "false",
        DB_POOL_SIZE: "2",
        DB_MAX_OVERFLOW: "0",
      },
    },
  ],
};
