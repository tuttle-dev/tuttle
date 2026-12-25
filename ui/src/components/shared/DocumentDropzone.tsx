import { useRef, useState } from "react";
import { FileUp } from "lucide-react";

const DOCUMENT_EXTENSIONS = [".pdf", ".txt", ".md", ".text"];

/** Click-or-drop target for a file to import: a document to be parsed with AI, or one of `extraExtensions`. */
export function DocumentDropzone({ hint, extraExtensions = [], onFileSelected }: {
  hint: string;
  /** Further file types the view reads itself, e.g. [".vcf"]. */
  extraExtensions?: string[];
  onFileSelected: (file: File) => void;
}) {
  const [dragOver, setDragOver] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const extensions = [...extraExtensions, ...DOCUMENT_EXTENSIONS];

  function handleDrop(e: React.DragEvent) {
    e.preventDefault(); setDragOver(false);
    const file = e.dataTransfer.files[0];
    if (file && extensions.some((ext) => file.name.toLowerCase().endsWith(ext))) onFileSelected(file);
  }

  function handleChoice(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = ""; // else choosing the same file again, once corrected, would do nothing
    if (file) onFileSelected(file);
  }

  return (
    <div
      onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
      onDragLeave={() => setDragOver(false)}
      onDrop={handleDrop}
      onClick={() => fileInputRef.current?.click()}
      className={`flex flex-col items-center justify-center gap-3 p-10 rounded-xl border-2 border-dashed cursor-pointer transition-colors
        ${dragOver ? "border-status-purple bg-status-purple/5" : "border-border-subtle hover:border-status-purple/50 hover:bg-status-purple/5"}`}
    >
      <FileUp size={32} strokeWidth={1.4} className="text-status-purple" />
      <div className="text-center">
        <p className="text-sm font-medium">Drop a document here</p>
        <p className="text-xs text-tertiary mt-1">{hint}</p>
      </div>
      <input ref={fileInputRef} type="file" className="hidden" accept={extensions.join(",")} onChange={handleChoice} />
    </div>
  );
}
