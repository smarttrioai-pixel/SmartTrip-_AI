"use client";

import React from "react";
import { CalendarDays, Compass, Info, Lightbulb, Utensils, Wallet } from "lucide-react";
import { cn } from "@/shared/lib/utils";

interface MarkdownRendererProps {
  content: string;
  className?: string;
}

function renderInline(text: string): React.ReactNode[] {
  const nodes: React.ReactNode[] = [];
  // Matches: [label](url), `code`, **bold**, __bold__, *italic*, _italic_
  const tokenRe =
    /(\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)|`([^`]+)`|\*\*([^*]+)\*\*|__([^_]+)__|\*([^*]+)\*|_([^_]+)_)/g;

  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let keyIdx = 0;

  while ((match = tokenRe.exec(text)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(text.slice(lastIndex, match.index));
    }

    if (match[2] && match[3]) {
      nodes.push(
        <a
          key={`a-${keyIdx++}`}
          href={match[3]}
          target="_blank"
          rel="noopener noreferrer"
          className="font-medium text-emerald-700 underline decoration-emerald-400 underline-offset-2 hover:text-emerald-800"
        >
          {match[2]}
        </a>
      );
    } else if (match[4]) {
      nodes.push(
        <code
          key={`c-${keyIdx++}`}
          className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[12px] text-slate-800"
        >
          {match[4]}
        </code>
      );
    } else if (match[5] || match[6]) {
      nodes.push(
        <strong key={`b-${keyIdx++}`} className="font-semibold text-slate-900">
          {match[5] || match[6]}
        </strong>
      );
    } else if (match[7] || match[8]) {
      nodes.push(
        <em key={`i-${keyIdx++}`} className="italic text-slate-700">
          {match[7] || match[8]}
        </em>
      );
    }

    lastIndex = tokenRe.lastIndex;
  }

  if (lastIndex < text.length) {
    nodes.push(text.slice(lastIndex));
  }

  return nodes.length ? nodes : [text];
}

function parseTableRow(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  return trimmed.split("|").map((cell) => cell.trim());
}

function isTableSeparator(line: string): boolean {
  const trimmed = line.trim();
  if (!trimmed.includes("|") && !trimmed.includes("-")) return false;
  const cells = parseTableRow(trimmed);
  return cells.length > 0 && cells.every((c) => /^:?-{2,}:?$/.test(c));
}

function detectTravelCardKind(
  headingText: string
): "day" | "budget" | "tips" | "food" | "places" | null {
  const lower = headingText.toLowerCase();
  if (/^day\s*\d+/i.test(lower)) return "day";
  if (/(budget|cost|expense|saving|price)/i.test(lower)) return "budget";
  if (/(restaurant|food|dining|eat|meal|cafe|breakfast|lunch|dinner)/i.test(lower)) return "food";
  if (/(recommended|attraction|highlight|must[- ]visit|places)/i.test(lower)) return "places";
  if (/(tip|packing|safety|custom|visa|transport|advice|checklist|reminder)/i.test(lower)) return "tips";
  return null;
}

export function MarkdownRenderer({ content, className }: MarkdownRendererProps) {
  const lines = (content || "").replace(/\r\n/g, "\n").split("\n");
  const blocks: React.ReactNode[] = [];
  let i = 0;
  let blockKey = 0;

  while (i < lines.length) {
    const line = lines[i] ?? "";
    const trimmed = line.trim();

    if (!trimmed) {
      i += 1;
      continue;
    }

    // Fenced code block
    if (trimmed.startsWith("```")) {
      const lang = trimmed.slice(3).trim();
      const codeLines: string[] = [];
      i += 1;
      while (i < lines.length && !(lines[i] ?? "").trim().startsWith("```")) {
        codeLines.push(lines[i] ?? "");
        i += 1;
      }
      i += 1; // skip closing ```
      blocks.push(
        <div
          key={`code-${blockKey++}`}
          className="my-2.5 overflow-x-auto rounded-xl border border-slate-200 bg-slate-900 p-3 text-xs text-slate-100"
        >
          {lang && (
            <div className="mb-1.5 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
              {lang}
            </div>
          )}
          <pre className="font-mono leading-relaxed">{codeLines.join("\n")}</pre>
        </div>
      );
      continue;
    }

    // Horizontal rule
    if (/^(-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
      blocks.push(<hr key={`hr-${blockKey++}`} className="my-3 border-slate-200/80" />);
      i += 1;
      continue;
    }

    // Markdown Table (header row + separator row + body rows)
    if (
      trimmed.includes("|") &&
      i + 1 < lines.length &&
      isTableSeparator(lines[i + 1] ?? "")
    ) {
      const headers = parseTableRow(trimmed);
      i += 2; // skip header + separator
      const rows: string[][] = [];
      while (i < lines.length) {
        const rowLine = (lines[i] ?? "").trim();
        if (!rowLine || !rowLine.includes("|")) break;
        rows.push(parseTableRow(rowLine));
        i += 1;
      }

      blocks.push(
        <div
          key={`tbl-${blockKey++}`}
          className="my-3 overflow-x-auto rounded-xl border border-slate-200 bg-white shadow-2xs"
        >
          <table className="min-w-full border-collapse text-left text-xs">
            <thead className="bg-emerald-50/80 text-emerald-950">
              <tr>
                {headers.map((h, idx) => (
                  <th
                    key={idx}
                    className="whitespace-nowrap border-b border-slate-200 px-3 py-2 font-semibold"
                  >
                    {renderInline(h)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {rows.map((row, rIdx) => (
                <tr key={rIdx} className="hover:bg-slate-50/70">
                  {headers.map((_, cIdx) => (
                    <td key={cIdx} className="px-3 py-2 align-top text-slate-700">
                      {renderInline(row[cIdx] ?? "")}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
      continue;
    }

    // Headings (# .. ####) -> Travel card wrapper when section matches Day / Budget / Tips / Food / Places
    const headingMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
    if (headingMatch) {
      const level = headingMatch[1]?.length ?? 3;
      const headingText = (headingMatch[2] ?? "").replace(/\*+/g, "").trim();
      const cardKind = detectTravelCardKind(headingText);
      i += 1;

      if (cardKind) {
        // Consume bullets / short lines belonging directly to this travel section until next heading or hr
        const sectionBody: string[] = [];
        while (i < lines.length) {
          const nextTrim = (lines[i] ?? "").trim();
          if (!nextTrim) {
            sectionBody.push("");
            i += 1;
            continue;
          }
          if (/^#{1,4}\s+/.test(nextTrim) || /^(-{3,}|\*{3,})$/.test(nextTrim)) break;
          if (nextTrim.includes("|") && i + 1 < lines.length && isTableSeparator(lines[i + 1] ?? "")) break;
          sectionBody.push(lines[i] ?? "");
          i += 1;
        }

        const cardStyle =
          cardKind === "day"
            ? {
                border: "border-emerald-200/80 bg-emerald-50/35",
                badge: "bg-emerald-600 text-white",
                Icon: CalendarDays,
              }
            : cardKind === "budget"
            ? {
                border: "border-amber-200/80 bg-amber-50/40",
                badge: "bg-amber-600 text-white",
                Icon: Wallet,
              }
            : cardKind === "food"
            ? {
                border: "border-orange-200/80 bg-orange-50/35",
                badge: "bg-orange-600 text-white",
                Icon: Utensils,
              }
            : cardKind === "places"
            ? {
                border: "border-teal-200/80 bg-teal-50/35",
                badge: "bg-teal-600 text-white",
                Icon: Compass,
              }
            : {
                border: "border-slate-200 bg-slate-50/70",
                badge: "bg-slate-700 text-white",
                Icon: Lightbulb,
              };

        const CardIcon = cardStyle.Icon;
        blocks.push(
          <div
            key={`card-${blockKey++}`}
            className={cn("my-2.5 rounded-xl border p-3.5", cardStyle.border)}
          >
            <div className="mb-2 flex items-center gap-2">
              <span
                className={cn(
                  "flex h-6 w-6 shrink-0 items-center justify-center rounded-lg",
                  cardStyle.badge
                )}
              >
                <CardIcon className="h-3.5 w-3.5" />
              </span>
              <h4 className="text-sm font-bold text-slate-900">{headingText}</h4>
            </div>
            {sectionBody.some((l) => l.trim()) && (
              <MarkdownRenderer content={sectionBody.join("\n")} className="space-y-1.5" />
            )}
          </div>
        );
        continue;
      }

      blocks.push(
        <div
          key={`h-${blockKey++}`}
          className={cn(
            "font-bold tracking-tight text-slate-900",
            level <= 2 ? "mt-3 mb-1.5 text-base" : "mt-2.5 mb-1 text-sm"
          )}
        >
          {renderInline(headingText)}
        </div>
      );
      continue;
    }

    // Blockquote
    if (trimmed.startsWith(">")) {
      const quoteLines: string[] = [];
      while (i < lines.length && (lines[i] ?? "").trim().startsWith(">")) {
        quoteLines.push((lines[i] ?? "").trim().replace(/^>\s?/, ""));
        i += 1;
      }
      blocks.push(
        <blockquote
          key={`bq-${blockKey++}`}
          className="my-2 flex gap-2 rounded-r-xl border-l-4 border-emerald-500 bg-emerald-50/40 px-3 py-2 text-xs text-slate-700"
        >
          <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-600" />
          <div className="space-y-1">{quoteLines.map((q, qi) => <p key={qi}>{renderInline(q)}</p>)}</div>
        </blockquote>
      );
      continue;
    }

    // Unordered list
    if (/^[-*•]\s+/.test(trimmed)) {
      const items: string[] = [];
      while (i < lines.length && /^[-*•]\s+/.test((lines[i] ?? "").trim())) {
        items.push((lines[i] ?? "").trim().replace(/^[-*•]\s+/, ""));
        i += 1;
      }
      blocks.push(
        <ul key={`ul-${blockKey++}`} className="my-1.5 space-y-1 pl-4 text-sm text-slate-700">
          {items.map((item, idx) => (
            <li key={idx} className="list-disc leading-relaxed marker:text-emerald-600">
              {renderInline(item)}
            </li>
          ))}
        </ul>
      );
      continue;
    }

    // Ordered list
    if (/^\d+\.\s+/.test(trimmed)) {
      const items: string[] = [];
      while (i < lines.length && /^\d+\.\s+/.test((lines[i] ?? "").trim())) {
        items.push((lines[i] ?? "").trim().replace(/^\d+\.\s+/, ""));
        i += 1;
      }
      blocks.push(
        <ol key={`ol-${blockKey++}`} className="my-1.5 space-y-1 pl-5 text-sm text-slate-700">
          {items.map((item, idx) => (
            <li key={idx} className="list-decimal leading-relaxed marker:font-semibold marker:text-emerald-700">
              {renderInline(item)}
            </li>
          ))}
        </ol>
      );
      continue;
    }

    // Paragraph (coalesce contiguous non-special lines)
    const paraLines: string[] = [trimmed];
    i += 1;
    while (i < lines.length) {
      const nxt = (lines[i] ?? "").trim();
      if (
        !nxt ||
        nxt.startsWith("```") ||
        nxt.startsWith(">") ||
        /^#{1,4}\s+/.test(nxt) ||
        /^[-*•]\s+/.test(nxt) ||
        /^\d+\.\s+/.test(nxt) ||
        /^(-{3,}|\*{3,}|_{3,})$/.test(nxt) ||
        (nxt.includes("|") && i + 1 < lines.length && isTableSeparator(lines[i + 1] ?? ""))
      ) {
        break;
      }
      paraLines.push(nxt);
      i += 1;
    }
    blocks.push(
      <p key={`p-${blockKey++}`} className="text-sm leading-relaxed text-slate-700">
        {renderInline(paraLines.join(" "))}
      </p>
    );
  }

  return <div className={cn("space-y-1.5", className)}>{blocks}</div>;
}
