/** Tauri uses SemVer. Display the numeric CHY revision as a fourth field. */
export function chyVersion(version: string): string {
  return version.replace(/^([0-9]+\.[0-9]+\.[0-9]+)\+([0-9]+)$/, "$1.$2");
}
