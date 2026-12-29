// revsurf: node=frontend.src.cart:addItem
// revsurf: node=frontend.src.validation:passwordProblem
import assert from "node:assert/strict";
import { test } from "node:test";
import { addItem } from "../../frontend/src/cart.js";
import { passwordProblem } from "../../frontend/src/validation.js";

test("adds to the same line", () => {
  const mug = { id: 3, name: "Mug", price_cents: 900 };
  assert.equal(addItem(addItem([], mug, 8), mug, 7)[0].quantity, 15);
});

test("checks a password", () => {
  assert.equal(passwordProblem("abcdefg1"), "");
  assert.notEqual(passwordProblem("abc1"), "");
});
