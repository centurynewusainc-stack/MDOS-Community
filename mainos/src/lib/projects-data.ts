export function initials(name: string) {
  // works for CJK: take first char; for latin, first letters
  if (/[\u4e00-\u9fa5]/.test(name)) return name.slice(-2);
  return name
    .split(/\s+/)
    .map((s) => s[0])
    .join("")
    .slice(0, 2)
    .toUpperCase();
}
