import { loadProducts, placeOrder, register } from "./api.js";
import { addItem, cartTotal, removeItem } from "./cart.js";
import { formatMoney } from "./format.js";
import { isValidEmail, passwordProblem } from "./validation.js";

const find = (id) => document.getElementById(id);
let cart = [];

function say(text) {
  find("message").textContent = text;
}

function row(text, label, onClick) {
  const item = document.createElement("li");
  const button = document.createElement("button");
  button.textContent = label;
  button.addEventListener("click", onClick);
  item.append(`${text} `, button);
  return item;
}

function changeCart(next) {
  cart = next;
  find("basket").replaceChildren(
    ...cart.map((line) =>
      row(`${line.quantity} × ${line.name}`, "Remove", () =>
        changeCart(removeItem(cart, line.productId))
      )
    )
  );
  find("total").textContent = formatMoney(cartTotal(cart));
}

async function showProducts() {
  const products = await loadProducts();
  find("products").replaceChildren(
    ...products.map((product) =>
      row(`${product.name}, ${formatMoney(product.price_cents)}`, "Add", () =>
        changeCart(addItem(cart, product))
      )
    )
  );
}

async function createAccount(event) {
  event.preventDefault();
  const form = new FormData(event.target);
  const email = form.get("email");
  const password = form.get("password");
  const problem = isValidEmail(email) ? passwordProblem(password) : "Enter a full email address";
  if (problem) return say(problem);
  try {
    await register(email, password);
    say("Account created");
  } catch (error) {
    say(error.message);
  }
}

async function checkout() {
  try {
    const order = await placeOrder(cart);
    changeCart([]);
    say(`Order ${order.id} placed. Total with delivery: ${formatMoney(order.total_cents)}`);
  } catch (error) {
    say(error.message);
  }
}

find("account").addEventListener("submit", createAccount);
find("checkout").addEventListener("click", checkout);
changeCart([]);
showProducts();
