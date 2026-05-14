import * as vscode from 'vscode';
import { MCPClient } from '../client/mcpClient';
import { DiagnosticManager } from '../diagnostics/diagnosticManager';
import { PerceptionArbiter, EventPriority } from './perceptionArbiter';
import { XrayLensProvider } from '../providers/xrayLensProvider';
import { DecorationManager } from '../ui/decorationManager';
import * as crypto from 'crypto';

/**
 * PerceptionController: The "Nervous System" of the Agent.
 * Listens to IDE events and feeds the "Brain" (MCP) to maintain 
 * a continuous perception pipeline.
 */
export class PerceptionController {
  private lastAbortController: AbortController | null = null;
  private lastState: any = null;
  private eventCounter = 0;
  private arbiter: PerceptionArbiter;
  private buffers = new Map<string, { timer: NodeJS.Timeout, priority: EventPriority }>();

  constructor(
    private client: MCPClient,
    private diagnostics: DiagnosticManager,
    private lensProvider: XrayLensProvider,
    private decorations: DecorationManager
  ) {
    this.arbiter = new PerceptionArbiter();
  }

  /**
   * [INGESTION BUFFER] Primary entrypoint for Nervous System signals.
   * Handles classification and semantic coalescing.
   */
  public onEdit(doc: vscode.TextDocument, priority: EventPriority = EventPriority.SAVE, forceEmit: boolean = false) {
    if (doc.uri.scheme !== 'file') return;

    const file = doc.uri.fsPath;
    const existing = this.buffers.get(file);

    if (existing) {
        clearTimeout(existing.timer);
        // Upgrade priority if needed
        if (priority < existing.priority) {
            existing.priority = priority;
        }
    }

    // Window: 0ms for IMMEDIATE, 50ms for SAVE, 300ms for TYPING
    const window = (priority === EventPriority.IMMEDIATE) ? 0 : (priority === EventPriority.SAVE) ? 50 : 300;

    const timer = setTimeout(() => {
        this.buffers.delete(file);
        this.dispatchToArbiter(doc, priority, forceEmit);
    }, window);

    this.buffers.set(file, { timer, priority });
  }

  private dispatchToArbiter(doc: vscode.TextDocument, priority: EventPriority, forceEmit: boolean) {
    this.eventCounter++;
    const event: any = {
        id: this.eventCounter,
        priority: priority,
        file: doc.uri.fsPath,
        payload: { content: doc.getText() },
        timestamp: Date.now(),
        callback: async () => {
            return this.processPerception(doc, forceEmit, event.id);
        }
    };

    this.arbiter.enqueue(event);
  }

  public dispose() {
    for (const entry of this.buffers.values()) {
      clearTimeout(entry.timer);
    }
    this.buffers.clear();
    this.arbiter.dispose();
  }

  private async processPerception(doc: vscode.TextDocument, forceEmit: boolean, eventId: number) {
    // Sequential Gate: Skip if a newer event already processed for this file
    // (Handled by Arbiter deduplication, but additional safety here)
    
    try {
      // 1. Brain Sync
      const content = doc.getText();
      const hash = crypto.createHash('sha256').update(content).digest('hex').substring(0, 8);
      const isTyping = !forceEmit;
      const inlineContent = content.length <= 512_000 ? content : undefined;
      
      const editor = vscode.window.activeTextEditor;
      const cursorOffset = (editor && editor.document.uri.fsPath === doc.uri.fsPath)
        ? editor.document.offsetAt(editor.selection.active)
        : undefined;

      const state = await this.client.perceive(
        isTyping ? 'typing' : 'save',
        doc.uri.fsPath, 
        inlineContent,
        eventId,
        hash,
        cursorOffset
      );
      const normalized = this.normalizePerception(state);

      // 2. Selective Emission Gate
      const shouldEmit = this.shouldEmit(this.lastState, normalized) || forceEmit;

      if (shouldEmit) {
        const formatted = this.formatPerception(normalized);
        console.log(`[Nervous System] EMITTING X-RAY SIGNAL (v${normalized.version} [EID:${eventId}]):\n${formatted}`);
        
        this.lastState = normalized;
        this.lensProvider.setState(normalized);

        // --- FILTER: Only show meaningful signals ---
        const isMeaningful = normalized.insight?.risk !== 'low';

        if (isMeaningful) {
            const confidenceStr = normalized.confidence ? ` (Conf: ${Math.round(normalized.confidence * 100)}%)` : '';
            
            this.diagnostics.add(doc.uri, {
                line: 1, 
                message: `[X-RAY SIGNAL] ${normalized.reason}${confidenceStr}`,
                severity: normalized.insight?.risk === 'high' ? 'Error' : 'Warning',
                type: 'xray_signal'
            });
            this.diagnostics.flush(doc.uri);
        }

        // Self-healing interventions removed (Advisory only)

        // --- DECORATIONS (V52) ---
        const editor = vscode.window.activeTextEditor;
        if (editor && editor.document.uri.fsPath === doc.uri.fsPath) {
            this.decorations.render(editor, normalized);
        }
      } else {
        this.diagnostics.clear(doc.uri);
        const editor = vscode.window.activeTextEditor;
        if (editor && editor.document.uri.fsPath === doc.uri.fsPath) {
            this.decorations.clear(editor);
        }
        console.log(`[Nervous System] SILENT UPDATE (v${normalized.version} [EID:${eventId}]) - Context stable.`);
      }
      
    } catch (e) {
      console.error('[Nervous System] Perception failure', e);
    }
  }

  private shouldEmit(oldState: any, newState: any): boolean {
    if (!oldState) return true;
    
    // 1. Risk Change
    if (oldState.insight?.risk !== newState.insight?.risk) return true;

    // 2. Critical Prediction detected
    if (newState.predicted && newState.predicted.some((p: any) => p.urgency === 'Critical')) {
        const oldHasCritical = oldState.predicted && oldState.predicted.some((p: any) => p.urgency === 'Critical');
        if (!oldHasCritical) return true; // New critical risk!
    }

    return false;
  }

  private normalizePerception(state: any): any {
    const risk = state?.insight?.risk || 'low';
    const confidence = state?.insight?.confidence ?? state?.confidence ?? 0;
    return {
      ...state,
      reason: state?.summary || state?.reason || 'No summary available.',
      confidence,
      impact: state?.data?.impact?.blast_radius ?? state?.impact ?? 0,
      signals: state?.signals || [],
      predicted: state?.predicted || [],
      version: state?.meta?.version || state?.snapshot_id || state?.version || 0,
    };
  }

  /**
   * [AMBIENT FORMATTER]
   * Translates PerceptionState into an infrastructure-for-thought presence.
   */
  private formatPerception(state: any): string {
    const lines: string[] = [];

    // --- V31.5: Corrected Urgency Section ---
    if (state.predicted && state.predicted.length > 0) {
      const critical = state.predicted.filter((s: any) => s.urgency === 'Critical');
      const planned = state.predicted.filter((s: any) => s.urgency === 'Plan');

      if (critical.length > 0) {
        lines.push("PREVENTIVE PERCEPTION (CRITICAL - ACT NOW):");
        critical.forEach((s: any) => lines.push(`- ${s.intent}: ${s.explanation}`));
        lines.push("");
      }

      if (planned.length > 0) {
        lines.push("PREVENTIVE PERCEPTION (PLAN FOR THIS):");
        planned.forEach((s: any) => lines.push(`- ${s.intent}: ${s.explanation}`));
        lines.push("");
      }
    }

    lines.push(`X-RAY SIGNAL (LIVE v${state.version}):`);
    lines.push(`- Summary: ${state.reason}`);
    lines.push(`- Risk: ${state.insight?.risk || 'low'} (${Math.round((state.confidence || 0) * 100)}% confidence)`);
    lines.push(`- Signals: ${state.signals.length > 0 ? state.signals.map((s: any) => s.kind).join(', ') : 'None detected'}`);

    if (state.root_cause) {
      lines.push("");
      lines.push("Root Cause Analysis:");
      lines.push(`- Trigger: ${state.root_cause.trigger}`);
      lines.push(`- Violation: ${state.root_cause.violation}`);
      lines.push(`- Broken Invariant: ${state.root_cause.broken_invariant}`);
    }

    return lines.join("\n");
  }

}
