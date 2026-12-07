export function hasNewerStableVersion(installed?: string, latest?: string) {
  const current = /^(\d+\.\d+(?:\.\d+){0,2})([a-zA-Z+-][a-zA-Z0-9.+-]*)?$/.exec(
    installed ?? "",
  );
  const target = /^(\d+\.\d+(?:\.\d+){0,2})$/.exec(latest ?? "");
  if (!current || !target) return false;

  const currentParts = current[1].split(".").map(Number);
  const targetParts = target[1].split(".").map(Number);
  for (
    let index = 0;
    index < Math.max(currentParts.length, targetParts.length);
    index++
  ) {
    const difference = (targetParts[index] ?? 0) - (currentParts[index] ?? 0);
    if (difference !== 0) return difference > 0;
  }

  // A stable release also upgrades a prerelease of the same version.
  return /^-?(?:alpha|beta|rc|dev|preview|a|b)\d*(?:[.-]|$)/i.test(
    current[2] ?? "",
  );
}
