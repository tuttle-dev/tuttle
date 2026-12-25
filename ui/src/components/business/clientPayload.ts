/** The address fields as `clients.save` and `contacts.save` take them. */
export interface AddressFields {
  street: string;
  number: string;
  city: string;
  postal_code: string;
  country: string;
}

/** A client read from a document. */
export interface ParsedClient {
  name: string;
  vat_number: string;
  /** Without any keys when the document has no address. */
  address: Partial<AddressFields>;
  contact_name_hint: string;
  selectedContactId?: number;
}

/** The address to save, or null when no field is filled in. */
export function addressOrNull(address: Partial<AddressFields>): Partial<AddressFields> | null {
  return Object.values(address).some((value) => value?.trim()) ? address : null;
}

/** What `clients.save` takes for a client read from a document. */
export function parsedClientPayload(parsed: ParsedClient): Record<string, unknown> {
  return {
    name: parsed.name,
    vat_number: parsed.vat_number || null,
    address: addressOrNull(parsed.address),
    invoicing_contact: parsed.selectedContactId ? { id: parsed.selectedContactId } : null,
  };
}
