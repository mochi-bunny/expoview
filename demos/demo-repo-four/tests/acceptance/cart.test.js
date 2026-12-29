// revsurf: node=frontend.src.cart:cartTotal
import assert from "node:assert/strict";
import { test } from "node:test";
import { cartTotal } from "../../frontend/src/cart.js";

test("adds up every line", () => {
  assert.equal(cartTotal([]), 0);
  assert.equal(cartTotal([{ priceCents: 1250, quantity: 2 }, { priceCents: 900, quantity: 1 }]), 3400);
});
