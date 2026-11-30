import { requireInheritedRunLock } from "./run-lock-guard.ts";

try {
  requireInheritedRunLock();
} catch (error) {
  const message = error instanceof Error ? error.message : String(error);
  console.error(`运行锁校验失败：${message}`);
  process.exit(1);
}
