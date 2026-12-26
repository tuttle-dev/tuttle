import assert from "node:assert/strict";
import { test } from "node:test";
import { clientFormPayload, parsedClientPayload } from "./clientPayload";

const address = { street: "Duct Lane", number: "12", city: "London", postal_code: "N1 7AA", country: "United Kingdom" };

test("everything read from a document is saved with the client", () => {
  const parsed = { name: "Central Services", vat_number: "GB123456789", address, contact_name_hint: "Sam", selectedContactId: 3 };

  assert.deepEqual(parsedClientPayload(parsed), {
    name: "Central Services", vat_number: "GB123456789", address, invoicing_contact: { id: 3 },
  });
});

test("what the document doesn't say is left empty", () => {
  const expected = { name: "Central Services", vat_number: null, address: null, invoicing_contact: null };
  const parsed = { name: "Central Services", vat_number: "", contact_name_hint: "" };

  assert.deepEqual(parsedClientPayload({ ...parsed, address: {} }), expected);
  assert.deepEqual(parsedClientPayload({ ...parsed, address: { street: "", city: " " } }), expected);
});

const form = {
  name: "Central Services", contactId: 3, vatNumber: "GB123456789", buyerReference: "04011000-12345-03", language: "en",
  street: "Duct Lane", number: "12", city: "London", postalCode: "N1 7AA", country: "United Kingdom",
};

test("the client form saves all of its fields", () => {
  const expected = { name: "Central Services", vat_number: "GB123456789", buyer_reference: "04011000-12345-03", language: "en", invoicing_contact: { id: 3 }, address };

  assert.deepEqual(clientFormPayload(form), expected);
  assert.deepEqual(clientFormPayload(form, 7), { id: 7, ...expected });
});

test("fields emptied in the client form are removed", () => {
  const empty = { name: "Central Services", contactId: null, vatNumber: "", buyerReference: "", language: "", street: "", number: "", city: "", postalCode: "", country: "" };

  assert.deepEqual(clientFormPayload(empty, 7), {
    id: 7, name: "Central Services", vat_number: null, buyer_reference: null, language: null, invoicing_contact: null, address: null,
  });
});
