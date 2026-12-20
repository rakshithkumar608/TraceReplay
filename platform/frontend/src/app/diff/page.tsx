"use client";

import React, { Suspense, useEffect, useState } from "react";
import { GitCompare, Sliders, RefreshCw, FileText, CheckCircle2, AlertTriangle } from "lucide-react";
import { api } from "@/lib/api";
import { Interaction, TestSession } from "@/types/api";
import { SemanticDiffViewer } from "@/components/diff/SemanticDiffViewer";

function calculateSimilarity(str1: string, str2: string): number {
  if (str1 === str2) return 1.0;
  if (!str1.length || !str2.length) return 0.0;

  const words1 = str1.trim().toLowerCase().split(/\s+/);
  const words2 = str2.trim().toLowerCase().split(/\s+/);
  const set1 = new Set(words1);
  const set2 = new Set(words2);

  let intersection = 0;
  for (const word of set1) {
    if (set2.has(word)) intersection++;
  }

  const union = new Set([...words1, ...words2]).size;
  return union === 0 ? 1.0 : intersection / union;
}

function formatSessionInteractions(session: TestSession, interactions: Interaction[]): string {
  return JSON.stringify(
    {
      session_name: session.session_name,
      mode: session.mode,
      status: session.status,
      total_tokens: session.total_tokens,
      total_cost_usd: session.total_cost_usd,
      interactions: interactions.map((inter) => ({
        step_index: inter.step_index,
        provider: inter.provider,
        model: inter.model,
        prompt_tokens: inter.prompt_tokens,
        completion_tokens: inter.completion_tokens,
        latency_ms: inter.latency_ms,
        response: inter.response_payload,
      })),
    },
    null,
    2
  );
}

function DiffContent() {
  const [sessions, setSessions] = useState<TestSession[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadingPair, setLoadingPair] = useState(false);
  const [sessionAId, setSessionAId] = useState<string>("");
  const [sessionBId, setSessionBId] = useState<string>("");
  const [threshold, setThreshold] = useState<number>(0.85);

  const [expectedText, setExpectedText] = useState<string>("");
  const [actualText, setActualText] = useState<string>("");

  useEffect(() => {
    let ignore = false;
    api
      .getSessions({ limit: 50 })
      .then((data) => {
        if (!ignore) {
          setSessions(data);
          setLoading(false);
        }
      })
      .catch((err) => {
        console.error("Failed to load sessions for diff:", err);
        if (!ignore) {
          setLoading(false);
        }
      });

    return () => {
      ignore = true;
    };
  }, []);

  const loadSessionIntoSide = async (sessionId: string, side: "a" | "b") => {
    if (side === "a") setSessionAId(sessionId);
    else setSessionBId(sessionId);

    if (!sessionId) {
      if (side === "a") setExpectedText("");
      else setActualText("");
      return;
    }

    const session = sessions.find((s) => s.id === sessionId);
    if (!session) return;

    try {
      setLoadingPair(true);
      const interactions = await api.getInteractions(sessionId);
      const formatted = formatSessionInteractions(session, interactions);
      if (side === "a") setExpectedText(formatted);
      else setActualText(formatted);
    } catch (err) {
      console.error("Failed to load session interactions:", err);
    } finally {
      setLoadingPair(false);
    }
  };

  const similarityScore = calculateSimilarity(expectedText, actualText);
  const isPassing = similarityScore >= threshold;

  return (
    <div className="space-y-8">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-600/20 text-indigo-400 border border-indigo-500/30">
              <GitCompare className="h-4 w-4" />
            </div>
            <h1 className="text-2xl font-bold tracking-tight text-zinc-100">
              Semantic Diff Inspector
            </h1>
          </div>
          <p className="text-xs text-zinc-400 mt-1">
            Compare two recorded sessions or paste outputs directly to inspect semantic drift
          </p>
        </div>

        <div className="flex items-center gap-3">
          <div
            className={`flex items-center gap-2 rounded-full border px-3.5 py-1.5 font-mono text-xs font-semibold ${
              isPassing
                ? "border-emerald-800 bg-emerald-950/70 text-emerald-300"
                : "border-rose-800 bg-rose-950/70 text-rose-300"
            }`}
          >
            {isPassing ? (
              <CheckCircle2 className="h-4 w-4 text-emerald-400" />
            ) : (
              <AlertTriangle className="h-4 w-4 text-rose-400" />
            )}
            <span>{(similarityScore * 100).toFixed(1)}% Match</span>
            <span className="text-[10px] text-zinc-400 font-normal">
              ({isPassing ? "PASSED" : "DIVERGED"})
            </span>
          </div>
        </div>
      </div>

      {/* Control Panel: Session A & B Pickers + Threshold Slider */}
      <div className="grid grid-cols-1 md:grid-cols-12 gap-4 rounded-xl border border-zinc-800 bg-zinc-900/60 p-4">
        <div className="md:col-span-4 flex flex-col justify-center">
          <label className="block text-xs font-mono text-zinc-400 mb-1.5 flex items-center gap-1.5">
            <FileText className="h-3.5 w-3.5 text-indigo-400" />
            <span>Baseline Session (A)</span>
          </label>
          <select
            value={sessionAId}
            onChange={(e) => loadSessionIntoSide(e.target.value, "a")}
            disabled={loading || loadingPair}
            className="w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-xs font-mono text-zinc-200 focus:border-indigo-500 focus:outline-none"
          >
            <option value="">-- Select baseline session --</option>
            {sessions.map((s) => (
              <option key={s.id} value={s.id}>
                {s.session_name} ({s.total_interactions} steps)
              </option>
            ))}
          </select>
        </div>

        <div className="md:col-span-4 flex flex-col justify-center">
          <label className="block text-xs font-mono text-zinc-400 mb-1.5 flex items-center gap-1.5">
            <FileText className="h-3.5 w-3.5 text-emerald-400" />
            <span>Candidate Session (B)</span>
          </label>
          <select
            value={sessionBId}
            onChange={(e) => loadSessionIntoSide(e.target.value, "b")}
            disabled={loading || loadingPair}
            className="w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-xs font-mono text-zinc-200 focus:border-indigo-500 focus:outline-none"
          >
            <option value="">-- Select candidate session --</option>
            {sessions.map((s) => (
              <option key={s.id} value={s.id}>
                {s.session_name} ({s.total_interactions} steps)
              </option>
            ))}
          </select>
        </div>

        <div className="md:col-span-4 flex flex-col justify-center">
          <div className="flex items-center justify-between text-xs font-mono mb-1.5">
            <span className="text-zinc-400 flex items-center gap-1.5">
              <Sliders className="h-3.5 w-3.5 text-indigo-400" />
              <span>Similarity Threshold:</span>
            </span>
            <span className="font-semibold text-zinc-200">
              {(threshold * 100).toFixed(0)}%
            </span>
          </div>
          <input
            type="range"
            min="0.50"
            max="1.00"
            step="0.01"
            value={threshold}
            onChange={(e) => setThreshold(parseFloat(e.target.value))}
            className="w-full accent-indigo-500 cursor-pointer"
          />
        </div>
      </div>

      {/* Editable Inputs Grid */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-4">
          <div className="flex items-center justify-between pb-2 border-b border-zinc-800 mb-3">
            <span className="font-mono text-xs font-semibold text-zinc-300">
              Baseline Payload (A)
            </span>
            <span className="rounded bg-zinc-800 px-2 py-0.5 text-[10px] font-mono text-zinc-400">
              JSON / Text
            </span>
          </div>
          <textarea
            value={expectedText}
            onChange={(e) => setExpectedText(e.target.value)}
            rows={10}
            className="w-full rounded-lg border border-zinc-800/80 bg-zinc-950 p-3 font-mono text-xs text-zinc-200 leading-relaxed focus:border-indigo-500 focus:outline-none"
            placeholder="Select Session A above or paste baseline JSON / text..."
          />
        </div>

        <div className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-4">
          <div className="flex items-center justify-between pb-2 border-b border-zinc-800 mb-3">
            <span className="font-mono text-xs font-semibold text-zinc-300">
              Candidate Payload (B)
            </span>
            <span className="rounded bg-indigo-950 text-indigo-300 border border-indigo-800/80 px-2 py-0.5 text-[10px] font-mono">
              JSON / Text
            </span>
          </div>
          <textarea
            value={actualText}
            onChange={(e) => setActualText(e.target.value)}
            rows={10}
            className="w-full rounded-lg border border-zinc-800/80 bg-zinc-950 p-3 font-mono text-xs text-zinc-200 leading-relaxed focus:border-indigo-500 focus:outline-none"
            placeholder="Select Session B above or paste candidate JSON / text..."
          />
        </div>
      </div>

      {/* Side-by-Side Visual Diff Inspector */}
      <SemanticDiffViewer
        expectedText={expectedText}
        actualText={actualText}
        similarityScore={similarityScore}
        threshold={threshold}
      />
    </div>
  );
}

export default function DiffPage() {
  return (
    <Suspense
      fallback={
        <div className="flex h-96 items-center justify-center font-mono text-xs text-zinc-400 gap-2">
          <RefreshCw className="h-4 w-4 animate-spin text-indigo-400" />
          <span>Loading Semantic Diff Inspector...</span>
        </div>
      }
    >
      <DiffContent />
    </Suspense>
  );
}
