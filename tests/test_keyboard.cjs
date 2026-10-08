"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { SUPER_L, SuperKeyState } = require("../web/keyboard-wire.js");

function translated(state, messages) {
  return messages.map((message) => state.translate(message)).filter((message) => message !== null);
}

test("mapped function key holds Super through heartbeat and releases it", () => {
  const state = new SuperKeyState("F8");
  assert.deepEqual(translated(state, ["kd,65477", "kh,65477", "ku,65477"]), [
    "kd," + SUPER_L,
    "kh," + SUPER_L,
    "ku," + SUPER_L,
  ]);
});

test("Off leaves physical function keys untouched", () => {
  const state = new SuperKeyState("Off");
  assert.deepEqual(translated(state, ["kd,65477", "kh,65477", "ku,65477"]), [
    "kd,65477",
    "kh,65477",
    "ku,65477",
  ]);
});

test("physical and mapped Super ownership release independently", () => {
  const state = new SuperKeyState("F8");
  assert.deepEqual(translated(state, [
    "kd,65477",
    "kd," + SUPER_L,
    "kh,65477," + SUPER_L,
    "ku,65477",
    "ku," + SUPER_L,
  ]), [
    "kd," + SUPER_L,
    "kh," + SUPER_L,
    "ku," + SUPER_L,
  ]);

  const reverse = new SuperKeyState("F8");
  assert.deepEqual(translated(reverse, [
    "kd," + SUPER_L,
    "kd,65477",
    "ku," + SUPER_L,
    "ku,65477",
  ]), ["kd," + SUPER_L, "ku," + SUPER_L]);
});

test("changing the mapping releases Super and suppresses the stale held key", () => {
  const state = new SuperKeyState("F8");
  const sent = [];
  assert.equal(state.translate("kd,65477"), "kd," + SUPER_L);
  state.setPreference("F9", (message) => sent.push(message));
  assert.deepEqual(sent, ["ku," + SUPER_L]);
  assert.equal(state.translate("kh,65477"), null);
  assert.equal(state.translate("ku,65477"), null);
  assert.equal(state.translate("kd,65478"), "kd," + SUPER_L);
  assert.equal(state.translate("kr"), "kr");
  assert.equal(state.translate("ku,65478"), "ku,65478");
});

test("a stray physical Super release cannot cancel a held mapped key", () => {
  const state = new SuperKeyState("F8");
  assert.deepEqual(translated(state, [
    "kd,65477", "ku," + SUPER_L, "kh,65477", "ku,65477",
  ]), ["kd," + SUPER_L, "kh," + SUPER_L, "ku," + SUPER_L]);
});

test("a changed selection suppresses old-key repeats until its physical release", () => {
  const state = new SuperKeyState("F8");
  state.translate("kd,65477");
  state.setPreference("Off", () => {});
  assert.equal(state.translate("kd,65477"), null);
  assert.equal(state.translate("ku,65477"), null);
  assert.equal(state.translate("kd,65477"), "kd,65477");
});
