// The basket is a list of { productId, name, priceCents, quantity }.

/** Add a product, or increase its quantity. */
export function addItem(cart, product, quantity = 1) {
  const existing = cart.find((line) => line.productId === product.id);
  if (existing) {
    return cart.map((line) =>
      line === existing ? { ...line, quantity: line.quantity + quantity } : line
    );
  }
  return [
    ...cart,
    { productId: product.id, name: product.name, priceCents: product.price_cents, quantity },
  ];
}

/** Take a product out of the basket. */
export function removeItem(cart, productId) {
  return cart.filter((line) => line.productId !== productId);
}

/** Price of everything in the basket, in cents. */
export function cartTotal(cart) {
  return cart.reduce((sum, line) => sum + line.priceCents * line.quantity, 0);
}
