import assert from "node:assert/strict";
import { test } from "node:test";
import { angleOf, dialScale, dragTo, pointAt, reachFor, snap, valueAt } from "./dial";

test("a scale reaches the highest value in round steps, whatever the currency", () => {
  assert.deepEqual(dialScale(4375), { max: 4500, step: 50 });
  assert.deepEqual(dialScale(612_000), { max: 700_000, step: 10_000 });
  for (const highest of [0.4, 3, 99, 1000, 4999, 5001, 123_456]) {
    const { max, step } = dialScale(highest);
    assert.ok(max >= highest && Number.isInteger(max / step), `${highest}: ${max} in steps of ${step}`);
  }
});

test("the dial goes beyond the income and beyond a salary already set", () => {
  assert.equal(reachFor(3200, null, 4000), 4000);
  assert.equal(reachFor(3200, 2000, 4000), 4000);
  assert.equal(reachFor(3200, 6000, 4000), 7500);
});

test("without an income, a small salary does not become the end of the dial", () => {
  for (const income of [0, -800]) {
    assert.equal(reachFor(income, null, 4000), 5000);
    assert.equal(reachFor(income, 50, 4000), 5000);
  }
});

test("a value snaps to a step and never to 0", () => {
  const scale = { max: 4500, step: 50 };
  assert.equal(snap(2874.4, scale), 2850);
  assert.equal(snap(0, scale), 50);
  assert.equal(snap(9000, scale), 4500);
});

test("the pointer finds the value drawn under it", () => {
  for (const value of [0, 700, 2250, 3100, 4500]) {
    const { x, y } = pointAt(angleOf(value, 4500), 0, 100);
    assert.ok(Math.abs(valueAt(x, y, 4500) - value) < 1e-6);
  }
});

test("in the gap at the bottom the nearer end counts", () => {
  assert.equal(valueAt(-10, 100, 4500), 0);
  assert.equal(valueAt(10, 100, 4500), 4500);
});

test("dragging across the gap stops at the end instead of jumping to the other", () => {
  assert.equal(dragTo(4400, 100, 4500), 4500);
  assert.equal(dragTo(100, 4400, 4500), 0);
  assert.equal(dragTo(2000, 2600, 4500), 2600);
});
