import assert from "node:assert/strict";
import { test } from "node:test";
import { parsedClientPayload } from "./clientPayload";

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
