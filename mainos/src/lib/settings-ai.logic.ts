export const SETTINGS_SECTION_IDS = [
  "profile",
  "organization",
  "api",
  "notifications",
  "email",
  "security",
  "appearance",
  "integrations",
  "data",
] as const;

export type SettingsSectionId = (typeof SETTINGS_SECTION_IDS)[number];

const ADMIN_ONLY_SECTIONS = new Set<SettingsSectionId>(["organization", "api", "email", "data"]);

export function parseSettingsSearch(search: Record<string, unknown>): {
  section?: SettingsSectionId;
} {
  const section = search.section;
  return {
    section:
      typeof section === "string" && SETTINGS_SECTION_IDS.includes(section as SettingsSectionId)
        ? (section as SettingsSectionId)
        : undefined,
  };
}

export function resolveSettingsSection(
  requested: string | undefined,
  isAdmin: boolean,
): SettingsSectionId {
  if (!SETTINGS_SECTION_IDS.includes(requested as SettingsSectionId)) {
    return "profile";
  }
  const section = requested as SettingsSectionId;
  return ADMIN_ONLY_SECTIONS.has(section) && !isAdmin ? "profile" : section;
}
