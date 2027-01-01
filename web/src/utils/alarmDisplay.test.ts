import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { formatCount, formatDurationSec } from "./alarmDisplay.ts";

describe("alarmDisplay", () => {
  it("时长按秒 → 分钟 → 小时 → 天逐级换算，空值给占位符", () => {
    assert.equal(formatDurationSec(0), "0 秒");
    assert.equal(formatDurationSec(59), "59 秒");
    assert.equal(formatDurationSec(164), "3 分钟");
    assert.equal(formatDurationSec(49474), "13.7 小时");
    assert.equal(formatDurationSec(1957332), "22.7 天");
    assert.equal(formatDurationSec(null), "—");
  });

  it("计数加千分位，小数与空值不伪装", () => {
    assert.equal(formatCount(41776), "41,776");
    assert.equal(formatCount(7), "7");
    assert.equal(formatCount(undefined), "—");
  });
});
