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

/** The client form's fields. */
export interface ClientFormData {
  name: string;
  contactId: number | null;
  street: string;
  number: string;
  city: string;
  postalCode: string;
  country: string;
  vatNumber: string;
  buyerReference: string;
  language: string;
}

/**
 * What `clients.save` takes for the client form, with the id of the client that
 * is edited. A field left empty is sent as null, which removes the old value;
 * leaving it out would keep it.
 */
export function clientFormPayload(data: ClientFormData, id?: number): Record<string, unknown> {
  const { street, number, city, postalCode, country } = data;
  return {
    ...(id === undefined ? {} : { id }),
    name: data.name,
    vat_number: data.vatNumber || null,
    buyer_reference: data.buyerReference.trim() || null,
    language: data.language || null,
    invoicing_contact: data.contactId ? { id: data.contactId } : null,
    address: addressOrNull({ street, number, city, postal_code: postalCode, country }),
  };
}
