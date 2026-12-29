import { useEffect, useState, useRef } from "react";
import {
  Users, Plus, X, Building2, FileUp, User, UserPlus, Save,
} from "lucide-react";
import { rpc } from "../../api/rpc";
import { str, num, entity as subEntity, fullName, initials, displayName } from "../../api/entity";
import { Toolbar, ToolbarButtonPrimary, ToolbarButtonSecondary, ListDetailLayout, LIST_ROW_PADDING } from "../shared/ToolbarButtons";
import { ListRow } from "../shared/SelectableList";
import { EditableClientContactRole } from "../shared/EditableClientContactRole";
import { EmptyStateIntro } from "../shared/EmptyStateIntro";
import { DetailHeader, DetailAction, DetailDeleteAction, DetailSubmit, DETAIL_PANE } from "../shared/DetailHeader";
import { EmailAddress } from "../shared/EmailAddress";
import { DetailFields, DetailField } from "../shared/DetailFields";
import { LoadError, LoadingState } from "../shared/LoadStates";
import { Section } from "../shared/Section";
import { DocumentDropzone } from "../shared/DocumentDropzone";
import { DocumentImportPanel } from "../shared/DocumentImportPanel";
import { FormField } from "../shared/FormField";
import { ParsedCard, AiField } from "../shared/ParsedCard";
import { useFieldRequirements } from "../../hooks/useFieldRequirements";
import { useAutoSelect } from "../../hooks/useAutoSelect";
import { useListSelection } from "../../hooks/useListSelection";
import { useAcceptParsed } from "../../hooks/useAcceptParsed";
import type { Entity } from "../../api/types";
import { hasNameOrCompany } from "./contactRules";
import { SystemContacts } from "./SystemContacts";

type Mode = "view" | "edit" | "create" | "import";

export function ContactsView() {
  const [contacts, setContacts] = useState<Entity[]>([]);
  const [clients, setClients] = useState<Record<string, Entity>>({});
  const [selected, setSelected] = useState<Entity | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);
  const [search, setSearch] = useState("");
  const [mode, setMode] = useState<Mode>("view");
  const [parsedContacts, setParsedContacts] = useState<ParsedContact[]>([]);
  const [readByAI, setReadByAI] = useState(false);
  const [parsing, setParsing] = useState(false);
  const [parseError, setParseError] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const selectedIdRef = useRef<number | null>(null);

  useEffect(() => { selectedIdRef.current = selected?.id ?? null; }, [selected]);
  useEffect(() => { load(); }, []);

  async function load(selectId?: number) {
    setLoading(true);
    setLoadFailed(false);
    const [res, clRes] = await Promise.all([
      rpc<Entity[]>("contacts.get_all"),
      rpc<Record<string, Entity>>("contacts.get_all_clients"),
    ]);
    setLoadFailed(!res.ok || !clRes.ok);
    if (res.ok && res.data) {
      setContacts(res.data);
      const currentId = selectId ?? selectedIdRef.current;
      if (currentId != null) {
        const updated = res.data.find((c) => c.id === currentId);
        setSelected(updated || null);
      }
    }
    if (clRes.ok && clRes.data) setClients(clRes.data);
    setLoading(false);
  }

  function startCreate() {
    setSelected(null);
    setMode("create");
  }

  function startImport() {
    setSelected(null);
    setParsedContacts([]);
    setParseError(null);
    setMode("import");
  }

  function selectContact(c: Entity) {
    setSelected(c);
    setMode("view");
  }

  async function handleSave(data: ContactFormData) {
    setSaveError(null);
    const hasAddress = data.street || data.number || data.city || data.postalCode || data.country;
    const contact: Record<string, unknown> = {
      first_name: data.firstName,
      last_name: data.lastName,
      email: data.email,
    };
    if (mode === "edit" && selected) {
      contact.id = selected.id;
      const addr = subEntity(selected, "address");
      if (hasAddress) {
        contact.address = {
          street: data.street,
          number: data.number,
          city: data.city,
          postal_code: data.postalCode,
          country: data.country,
          ...(addr ? { id: addr.id } : {}),
        };
      } else if (addr) {
        // all address fields cleared — signal backend to remove address
        contact.address = null;
      }
    } else if (hasAddress) {
      contact.address = {
        street: data.street,
        number: data.number,
        city: data.city,
        postal_code: data.postalCode,
        country: data.country,
      };
    }
    const res = await rpc<Entity>("contacts.save", { contact });
    if (res.ok) {
      setSaveError(null);
      setMode("view");
      await load(res.data?.id);
    } else {
      setSaveError(res.error || "Failed to save contact.");
    }
  }

  async function handleDelete(id: number) {
    const res = await rpc("contacts.delete", { id });
    if (res.ok) {
      setMode("view");
      await load();
    }
  }

  async function handleFileImport(file: File, withAI: boolean) {
    setReadByAI(withAI);
    setParsing(withAI);
    setParseError(null);
    setParsedContacts([]);
    try {
      const buffer = await file.arrayBuffer();
      const base64 = btoa(
        new Uint8Array(buffer).reduce((data, byte) => data + String.fromCharCode(byte), "")
      );
      const res = withAI
        ? await rpc<ParsedContact[]>("llm.parse_document", {
            file_base64: base64,
            file_name: file.name,
            entity_type: "contact",
          })
        : await rpc<ParsedContact[]>("contacts.parse_vcard", { content: base64, name: file.name });
      if (res.ok && res.data) {
        setParsedContacts(res.data);
        setParseError(res.data.length === 0 ? "No contacts found in the document." : res.warning);
      } else {
        setParseError(res.error || "Failed to parse document.");
      }
    } catch (err) {
      setParseError(String(err));
    }
    setParsing(false);
  }

  async function handleSystemList(listId: string | null) {
    setReadByAI(false);
    setParseError(null);
    const res = await rpc<ParsedContact[]>("contacts.read_system_list", { list_id: listId });
    if (res.ok && res.data) setParsedContacts(res.data);
    else setParseError(res.error || "Your contacts could not be read.");
    return res.ok;
  }

  const { accept, acceptAll } = useAcceptParsed({
    entries: parsedContacts, setEntries: setParsedContacts, save: (contact) => rpc("contacts.save", { contact }),
    nameOf: parsedName, setError: setParseError, reload: load, close: () => setMode("view"),
  });

  function discardContact(parsed: ParsedContact) {
    setParsedContacts((prev) => prev.filter((c) => c !== parsed));
  }

  function updateParsedContact(index: number, updated: ParsedContact) {
    setParsedContacts((prev) => prev.map((c, i) => i === index ? updated : c));
  }

  const sorted = [...contacts].sort((a, b) => {
    const aLast = str(a, "last_name") || str(a, "company") || str(a, "name") || "";
    const bLast = str(b, "last_name") || str(b, "company") || str(b, "name") || "";
    return aLast.localeCompare(bLast);
  });

  const filtered = sorted.filter((c) => {
    if (!search) return true;
    const q = search.toLowerCase();
    const name = displayName(c).toLowerCase();
    const email = str(c, "email").toLowerCase();
    const company = str(c, "company").toLowerCase();
    return name.includes(q) || email.includes(q) || company.includes(q);
  });

  useAutoSelect(contacts, filtered, selected, setSelected, { enabled: mode === "view" });
  const selection = useListSelection({
    kind: "contacts", rows: filtered, keyOf: (c) => c.id, detail: { shown: selected, show: selectContact }, enabled: mode === "view",
  });

  return (
    <div className="flex flex-col h-full">
      <Toolbar title="Contacts"
        actions={<>
          <ToolbarButtonPrimary icon={<Plus size={13} />} label="New" onClick={startCreate} />
          <ToolbarButtonSecondary icon={<FileUp size={13} />} label="Import" onClick={startImport} />
        </>}
        search={{ value: search, onChange: setSearch }}
      />

      {loadFailed && mode === "view" ? (
        <LoadError what="contacts" onRetry={load} />
      ) : loading && contacts.length === 0 ? (
        <LoadingState />
      ) : contacts.length === 0 && mode === "view" ? (
        <EmptyStateIntro icon={Users} description="Contacts are people in your professional network — colleagues at client companies, or other collaborators." />
      ) : (
      <ListDetailLayout selection={selection}
        footer={<>{filtered.length} contact{filtered.length !== 1 ? "s" : ""}</>}
        list={filtered.length === 0
          ? <div className="p-4 text-sm text-center text-tertiary">No matches.</div>
          : filtered.map((c) => <ContactRow key={c.id} contact={c} />)
        }
        detail={mode === "import" ? (
            <DocumentImportPanel title="Import Contacts" icon={<FileUp size={18} />} noun="contact"
              fileDropzone={
                <DocumentDropzone title="Drop a vCard here" hint=".vcf from any address book" extensions={[".vcf"]}
                  onFileSelected={(file) => handleFileImport(file, false)} />
              }
              otherSource={window.tuttle?.platform === "darwin" && (
                <SystemContacts onChoose={handleSystemList} onError={setParseError} />
              )}
              readByAI={readByAI}
              count={parsedContacts.length}
              parsing={parsing}
              parseError={parseError}
              onFileSelected={(file) => handleFileImport(file, true)}
              onAcceptAll={acceptAll}
              onClose={() => setMode("view")}
            >
              {parsedContacts.map((c, i) => (
                <ParsedContactCard key={i} contact={c} readByAI={readByAI}
                  onAccept={() => accept(c)}
                  onDiscard={() => discardContact(c)}
                  onUpdate={(updated) => updateParsedContact(i, updated)}
                />
              ))}
            </DocumentImportPanel>
          ) : mode === "create" ? (
            <ContactForm clients={clients} onSave={handleSave} onCancel={() => { setMode("view"); }} error={saveError} />
          ) : mode === "edit" && selected ? (
            <ContactForm contact={selected} clients={clients} onSave={handleSave}
              onCancel={() => setMode("view")} error={saveError} />
          ) : selected ? (
            <ContactDetail contact={selected} clients={clients}
              onEdit={() => setMode("edit")}
              onDelete={() => handleDelete(selected.id)} />
          ) : (
            <div className="flex flex-col items-center justify-center h-full gap-2 text-tertiary">
              <Users size={36} strokeWidth={1.2} />
              <span className="text-sm">Select a contact</span>
            </div>
          )
        }
      />
      )}
    </div>
  );
}

/* ---------- List row ---------- */

function ContactRow({ contact }: { contact: Entity }) {
  const name = displayName(contact);
  const email = str(contact, "email");
  const company = str(contact, "company");
  const ini = initials(contact);

  return (
    <ListRow rowKey={contact.id} className={`${LIST_ROW_PADDING} flex items-center gap-3`}>
      <div className="w-9 h-9 rounded-full bg-bg-card flex items-center justify-center text-sm font-semibold text-secondary shrink-0">
        {ini}
      </div>
      <div className="min-w-0">
        <div className="text-sm font-medium truncate">{name}</div>
        {company ? (
          <div className="text-xs text-tertiary truncate">{company}</div>
        ) : email && (
          <div className="flex text-xs text-tertiary"><EmailAddress address={email} compact /></div>
        )}
      </div>
    </ListRow>
  );
}

/* ---------- Detail view ---------- */

function ContactDetail({ contact, clients, onEdit, onDelete }: {
  contact: Entity; clients: Record<string, Entity>;
  onEdit: () => void; onDelete: () => void;
}) {
  const name = displayName(contact);
  const ini = initials(contact);
  const email = str(contact, "email");
  const addr = subEntity(contact, "address");

  const addrParts = addr ? [
    [str(addr, "street"), str(addr, "number")].filter(Boolean).join(" "),
    [str(addr, "postal_code"), str(addr, "city")].filter(Boolean).join(" "),
    str(addr, "country"),
  ].filter(Boolean) : [];

  const [assocs, setAssocs] = useState<Entity[]>([]);
  const [addingClient, setAddingClient] = useState(false);
  const [newClientId, setNewClientId] = useState<number | null>(null);
  const [newRole, setNewRole] = useState("");

  useEffect(() => { loadAssocs(); }, [contact.id]);

  async function loadAssocs() {
    const res = await rpc<Entity[]>("contacts.get_clients_for_contact", { contact_id: contact.id });
    if (res.ok && res.data) setAssocs(res.data);
    else setAssocs([]);
  }

  async function addClient() {
    if (!newClientId) return;
    await rpc("contacts.add_client_to_contact", {
      contact_id: contact.id, client_id: newClientId, role: newRole || null,
    });
    setNewClientId(null);
    setNewRole("");
    setAddingClient(false);
    await loadAssocs();
  }

  async function removeAssoc(id: number) {
    await rpc("contacts.remove_client_contact", { association_id: id });
    await loadAssocs();
  }

  const clientList = Object.values(clients);
  const linkedClientIds = new Set(assocs.map((a) => num(a, "client_id")));

  return (
    <div className={`${DETAIL_PANE} space-y-6`}>
      <DetailHeader avatar={ini} title={name}
        actions={<>
          <DetailAction label="Edit" onClick={onEdit} />
          <DetailDeleteAction key={contact.id} label="Delete contact" onDelete={onDelete} />
        </>} />

      {(email || addrParts.length > 0) && (
        <DetailFields>
          {email && <DetailField label="Email" wide><EmailAddress address={email} /></DetailField>}
          {addrParts.length > 0 && (
            <DetailField label="Address">
              {addrParts.map((line, i) => <div key={i}>{line}</div>)}
            </DetailField>
          )}
        </DetailFields>
      )}

      {/* Companies (many-to-many via ClientContact) */}
      <div className="space-y-3">
        <div className="flex items-center justify-between">
          <div className="text-xs font-semibold uppercase tracking-wider text-secondary">Companies</div>
          {!addingClient && (
            <button onClick={() => setAddingClient(true)}
              className="flex items-center gap-1 text-xs text-secondary hover:text-primary transition-colors">
              <UserPlus size={13} /> Add
            </button>
          )}
        </div>

        {assocs.length === 0 && !addingClient && (
          <div className="text-sm text-tertiary">No companies linked yet.</div>
        )}

        {assocs.map((a) => {
          const clientName = str(a, "client_name");
          const role = str(a, "role");
          return (
            <div key={a.id} className="flex items-center gap-3 p-3 rounded-lg bg-bg-card border border-border-subtle group">
              <span className="text-tertiary"><Building2 size={14} /></span>
              <div className="flex-1 min-w-0">
                <div className="text-sm font-medium truncate">{clientName || `Client #${num(a, "client_id")}`}</div>
                <EditableClientContactRole associationId={a.id} role={role} onUpdated={loadAssocs}
                  updateMethod="contacts.update_client_contact_role" />
              </div>
              <button onClick={() => removeAssoc(a.id)}
                className="opacity-0 group-hover:opacity-100 p-1 rounded text-secondary hover:text-status-danger transition-all"
                title="Remove company">
                <X size={14} />
              </button>
            </div>
          );
        })}

        {addingClient && (
          <div className="p-3 rounded-lg bg-bg-card border border-border-subtle space-y-2">
            <select value={newClientId ?? ""} onChange={(e) => setNewClientId(e.target.value ? Number(e.target.value) : null)}
              className="w-full px-3 py-2 rounded-md text-sm bg-bg-sidebar text-primary border border-border-subtle outline-none focus:border-accent transition-colors">
              <option value="">— Select client —</option>
              {clientList.filter((c) => !linkedClientIds.has(c.id)).map((c) => (
                <option key={c.id} value={c.id}>{str(c, "name")}</option>
              ))}
            </select>
            <input type="text" placeholder="Role (optional), e.g. project lead, accountant" value={newRole}
              onChange={(e) => setNewRole(e.target.value)}
              className="w-full px-3 py-2 rounded-md text-sm bg-bg-sidebar text-primary border border-border-subtle outline-none focus:border-accent transition-colors placeholder:text-muted" />
            <div className="flex items-center gap-2 justify-end">
              <button onClick={() => { setAddingClient(false); setNewClientId(null); setNewRole(""); }}
                className="px-2.5 py-1 rounded text-xs text-secondary hover:text-primary transition-colors">Cancel</button>
              <button onClick={addClient} disabled={!newClientId}
                className="px-2.5 py-1 rounded text-xs font-medium text-primary bg-accent/20 hover:bg-accent/30 border border-accent/30 transition-colors disabled:opacity-40">
                Add
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

/* ---------- Create/Edit form ---------- */

interface ContactFormData {
  firstName: string;
  lastName: string;
  email: string;
  street: string;
  number: string;
  city: string;
  postalCode: string;
  country: string;
}

function formDataFromEntity(contact?: Entity): ContactFormData {
  if (!contact) return { firstName: "", lastName: "", email: "", street: "", number: "", city: "", postalCode: "", country: "" };
  const addr = subEntity(contact, "address");
  return {
    firstName: str(contact, "first_name"),
    lastName: str(contact, "last_name"),
    email: str(contact, "email"),
    street: addr ? str(addr, "street") : "",
    number: addr ? str(addr, "number") : "",
    city: addr ? str(addr, "city") : "",
    postalCode: addr ? str(addr, "postal_code") : "",
    country: addr ? str(addr, "country") : "",
  };
}

function ContactForm({ contact, clients, onSave, onCancel, error }: {
  contact?: Entity; clients: Record<string, Entity>;
  onSave: (data: ContactFormData) => void; onCancel: () => void;
  error?: string | null;
}) {
  const { isRequired } = useFieldRequirements("contacts");
  const [form, setForm] = useState<ContactFormData>(() => formDataFromEntity(contact));
  const [saving, setSaving] = useState(false);
  const isNew = !contact;

  const [assocs, setAssocs] = useState<Entity[]>([]);
  const [addingClient, setAddingClient] = useState(false);
  const [newClientId, setNewClientId] = useState<number | null>(null);
  const [newRole, setNewRole] = useState("");

  useEffect(() => { if (contact) loadAssocs(); }, [contact?.id]);

  async function loadAssocs() {
    if (!contact) return;
    const res = await rpc<Entity[]>("contacts.get_clients_for_contact", { contact_id: contact.id });
    if (res.ok && res.data) setAssocs(res.data);
  }

  async function addClient() {
    if (!newClientId || !contact) return;
    await rpc("contacts.add_client_to_contact", {
      contact_id: contact.id, client_id: newClientId, role: newRole || null,
    });
    setNewClientId(null);
    setNewRole("");
    setAddingClient(false);
    await loadAssocs();
  }

  async function removeAssoc(id: number) {
    await rpc("contacts.remove_client_contact", { association_id: id });
    await loadAssocs();
  }

  function update(field: keyof ContactFormData, value: string) {
    setForm((prev) => ({ ...prev, [field]: value }));
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    await onSave(form);
    setSaving(false);
  }

  // The form has no field for the company, but an imported contact may have nothing else.
  const canSave = hasNameOrCompany({
    first_name: form.firstName, last_name: form.lastName, company: contact ? str(contact, "company") : "",
  });
  const clientList = Object.values(clients);
  const linkedClientIds = new Set(assocs.map((a) => num(a, "client_id")));

  return (
    <form onSubmit={handleSubmit} className={`${DETAIL_PANE} space-y-5`}>
      <DetailHeader title={isNew ? "New Contact" : "Edit Contact"}
        actions={<>
          <DetailAction label="Cancel" onClick={onCancel} />
          <DetailSubmit label={saving ? "Saving…" : "Save"} disabled={saving || !canSave} />
        </>} />

      <p className="text-xs text-muted"><span className="text-accent">*</span> Required</p>

      <Section title="Name">
        <div className="grid grid-cols-2 gap-3">
          <FormField label="First Name" value={form.firstName} onChange={(v) => update("firstName", v)} autoFocus required={isRequired("first_name")} />
          <FormField label="Last Name" value={form.lastName} onChange={(v) => update("lastName", v)} required={isRequired("last_name")} />
        </div>
      </Section>

      <Section title="Details">
        <FormField label="Email" value={form.email} onChange={(v) => update("email", v)} type="email" />
      </Section>

      <Section title="Address">
        <div className="grid grid-cols-2 gap-3">
          <FormField label="Street" value={form.street} onChange={(v) => update("street", v)} />
          <FormField label="Number" value={form.number} onChange={(v) => update("number", v)} />
          <FormField label="City" value={form.city} onChange={(v) => update("city", v)} />
          <FormField label="Postal Code" value={form.postalCode} onChange={(v) => update("postalCode", v)} />
          <FormField label="Country" value={form.country} onChange={(v) => update("country", v)} />
        </div>
      </Section>

      {error && <p className="text-xs text-status-danger">{error}</p>}

      {/* Companies — live-managed via RPC (only for existing contacts) */}
      {contact && (
        <Section title="Companies">
          {assocs.length === 0 && !addingClient && (
            <div className="text-sm text-tertiary">No companies linked yet.</div>
          )}
          <div className="space-y-2">
            {assocs.map((a) => {
              const clientName = str(a, "client_name");
              const role = str(a, "role");
              return (
                <div key={a.id} className="flex items-center gap-3 p-3 rounded-lg bg-bg-card border border-border-subtle group">
                  <span className="text-tertiary"><Building2 size={14} /></span>
                  <div className="flex-1 min-w-0">
                    <div className="text-sm font-medium truncate">{clientName || `Client #${num(a, "client_id")}`}</div>
                    <EditableClientContactRole associationId={a.id} role={role} onUpdated={loadAssocs}
                  updateMethod="contacts.update_client_contact_role" />
                  </div>
                  <button type="button" onClick={() => removeAssoc(a.id)}
                    className="opacity-0 group-hover:opacity-100 p-1 rounded text-secondary hover:text-status-danger transition-all"
                    title="Remove company">
                    <X size={14} />
                  </button>
                </div>
              );
            })}
          </div>
          {addingClient ? (
            <div className="p-3 rounded-lg bg-bg-card border border-border-subtle space-y-2 mt-2">
              <select value={newClientId ?? ""} onChange={(e) => setNewClientId(e.target.value ? Number(e.target.value) : null)}
                className="w-full px-3 py-2 rounded-md text-sm bg-bg-sidebar text-primary border border-border-subtle outline-none focus:border-accent transition-colors">
                <option value="">— Select client —</option>
                {clientList.filter((c) => !linkedClientIds.has(c.id)).map((c) => (
                  <option key={c.id} value={c.id}>{str(c, "name")}</option>
                ))}
              </select>
              <input type="text" placeholder="Role (optional), e.g. project lead, accountant" value={newRole}
                onChange={(e) => setNewRole(e.target.value)}
                className="w-full px-3 py-2 rounded-md text-sm bg-bg-sidebar text-primary border border-border-subtle outline-none focus:border-accent transition-colors placeholder:text-muted" />
              <div className="flex items-center gap-2 justify-end">
                <button type="button" onClick={() => { setAddingClient(false); setNewClientId(null); setNewRole(""); }}
                  className="px-2.5 py-1 rounded text-xs text-secondary hover:text-primary transition-colors">Cancel</button>
                <button type="button" onClick={addClient} disabled={!newClientId}
                  className="px-2.5 py-1 rounded text-xs font-medium text-primary bg-accent/20 hover:bg-accent/30 border border-accent/30 transition-colors disabled:opacity-40">
                  Add
                </button>
              </div>
            </div>
          ) : (
            <button type="button" onClick={() => setAddingClient(true)}
              className="flex items-center gap-1 text-xs text-secondary hover:text-primary transition-colors mt-2">
              <UserPlus size={13} /> Add company
            </button>
          )}
        </Section>
      )}
    </form>
  );
}

/* ---------- File Import ---------- */

interface ParsedContact {
  first_name: string;
  last_name: string;
  company: string;
  email: string;
  address: {
    street: string;
    number: string;
    city: string;
    postal_code: string;
    country: string;
  };
}

/* ---------- Parsed Contact Approval Card ---------- */

function parsedName(c: ParsedContact): string {
  return [c.first_name, c.last_name].filter(Boolean).join(" ") || c.company || "(unnamed)";
}

function ParsedContactCard({ contact, readByAI, onAccept, onDiscard, onUpdate }: {
  contact: ParsedContact;
  readByAI: boolean;
  onAccept: () => void;
  onDiscard: () => void;
  onUpdate: (c: ParsedContact) => void;
}) {
  function updateField(field: keyof ParsedContact, value: string) {
    onUpdate({ ...contact, [field]: value });
  }

  function updateAddr(field: string, value: string) {
    onUpdate({ ...contact, address: { ...contact.address, [field]: value } });
  }

  const valid = hasNameOrCompany(contact);

  return (
    <ParsedCard title={parsedName(contact)} icon={readByAI ? undefined : <User size={14} />}
      onAccept={onAccept} onDiscard={onDiscard} canAccept={valid}
      acceptTitle={valid ? "Accept and save" : "Missing: Name or Company"} discardTitle="Discard">
      {!valid && (
        <p className="text-xs text-status-warning">
          Required: Name or Company
        </p>
      )}

      <div className="grid grid-cols-2 gap-2">
        <AiField label="First Name" value={contact.first_name} onChange={(v) => updateField("first_name", v)} />
        <AiField label="Last Name" value={contact.last_name} onChange={(v) => updateField("last_name", v)} />
        <AiField label="Company" value={contact.company} onChange={(v) => updateField("company", v)} />
        <AiField label="Email" value={contact.email} onChange={(v) => updateField("email", v)} />
      </div>

      <div className="grid grid-cols-2 gap-2">
        <AiField label="Street" value={contact.address.street} onChange={(v) => updateAddr("street", v)} />
        <AiField label="Number" value={contact.address.number} onChange={(v) => updateAddr("number", v)} />
        <AiField label="City" value={contact.address.city} onChange={(v) => updateAddr("city", v)} />
        <AiField label="Postal Code" value={contact.address.postal_code} onChange={(v) => updateAddr("postal_code", v)} />
        <AiField label="Country" value={contact.address.country} onChange={(v) => updateAddr("country", v)} />
      </div>
    </ParsedCard>
  );
}
