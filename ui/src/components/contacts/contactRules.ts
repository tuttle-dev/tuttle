/** Whether a contact can be told apart: it needs a first name, a last name or a company. */
export function hasNameOrCompany(contact: { first_name: string; last_name: string; company: string }): boolean {
  return [contact.first_name, contact.last_name, contact.company].some((name) => name.trim() !== "");
}
