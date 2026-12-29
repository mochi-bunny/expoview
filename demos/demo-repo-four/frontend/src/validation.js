/** Explain what is wrong with a new password, or return an empty string. */
export function passwordProblem(password) {
  if (password.length < 8) return "Use a longer password";
  if (!/[0-9]/.test(password)) return "Add at least one number";
  return "";
}

/** Check that an email address looks complete. */
export function isValidEmail(value) {
  return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value.trim());
}
