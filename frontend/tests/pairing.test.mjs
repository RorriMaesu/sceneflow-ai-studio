import { test } from "node:test";
import assert from "node:assert/strict";
import { readPairingInput } from "../src/pairing.ts";

const fallback = "http://127.0.0.1:8770";
test("one-use links connect the browser to the originating workspace port", () => {
  assert.deepEqual(readPairingInput("  http://localhost:8774/#pair=a0B-x_Y  ", fallback), {
    origin: "http://localhost:8774", code: "a0B-x_Y",
  });
  assert.deepEqual(readPairingInput("  a0B-x_Y  ", fallback), { origin: fallback, code: "a0B-x_Y" });
});

test("invalid links and URLs outside the local studio are rejected before pairing", () => {
  for (const value of ["", "two words", "https://example.com/#pair=abc", "http://localhost.evil.example/#pair=x",
    "http://localhost/x#pair=abc", "http://local@localhost/#pair=abc", "http://localhost/#pair=", "javascript:alert(1)"]) {
    assert.throws(() => readPairingInput(value, fallback));
  }
  assert.throws(() => readPairingInput("abc", "http://example.com"));
});
