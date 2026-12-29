let token = "";

/** Call the shop API and return its JSON reply. */
export async function request(method, path, body) {
  const response = await fetch(`/api${path}`, {
    method,
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
    body: body ? JSON.stringify(body) : undefined,
  });
  const reply = await response.json();
  if (!response.ok) throw new Error(reply.error);
  return reply;
}

export async function loadProducts() {
  return (await request("GET", "/products")).products;
}

export async function register(email, password) {
  token = (await request("POST", "/register", { email, password })).token;
}

export function placeOrder(cart) {
  const items = cart.map((line) => ({ product_id: line.productId, quantity: line.quantity }));
  return request("POST", "/orders", { items });
}
