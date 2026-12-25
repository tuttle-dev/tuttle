import assert from "node:assert/strict";
import { test } from "node:test";
import { hasNameOrCompany } from "./contactRules";

const nobody = { first_name: "", last_name: "", company: "" };

test("one name or a company is enough for a contact", () => {
  assert.ok(hasNameOrCompany({ ...nobody, first_name: "Harry" }));
  assert.ok(hasNameOrCompany({ ...nobody, last_name: "Tuttle" }));
  assert.ok(hasNameOrCompany({ ...nobody, company: "Central Services" }));
});

test("a contact without any of them can't be saved", () => {
  assert.ok(!hasNameOrCompany(nobody));
  assert.ok(!hasNameOrCompany({ ...nobody, first_name: "  " }));
});
