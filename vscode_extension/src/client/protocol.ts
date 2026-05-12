export type StreamEvent = 
  | { type: 'INDEX_UPDATE', file: string, req_id: number, generation: number }
  | { type: 'FINDING', file: string, line: number, severity: string, message: string, req_id: number, generation: number }
  | { type: 'TRACE_FOUND', trace_id: string, root: string, req_id: number, generation: number }
  | { type: 'TRACE_UPDATE', trace_id: string, nodes: TraceNode[], edges: TraceEdge[], req_id: number, generation: number }
  | { type: 'TRACE_COMPLETE', trace_id: string, risk: string, confidence: number, req_id: number, generation: number }
  | { type: 'DONE', req_id: number, generation: number };

export type TraceNode = {
  id: string;
  label: string;
  file?: string;
  line?: number;
  kind: 'source' | 'transform' | 'sink';
  risk?: 'LOW' | 'MEDIUM' | 'HIGH';
};

export type TraceEdge = {
  from: string;
  to: string;
};

export interface RPCRequest {
  method: string;
  params: any;
  id?: number;
  generation?: number;
}

export interface RPCResponse {
  id?: number;
  result?: any;
  error?: string;
  generation?: number;
}
