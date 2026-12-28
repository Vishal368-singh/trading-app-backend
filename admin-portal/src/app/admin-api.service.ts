import { HttpClient, HttpHeaders, HttpParams } from '@angular/common/http';
import { Injectable, signal } from '@angular/core';
import { firstValueFrom } from 'rxjs';

export type Segment = 'EQUITY' | 'FO' | 'COMMODITY';
export interface Plan {
  id: string; segment: Segment; plan_type: string; billing_period: 'monthly' | 'quarterly' | 'yearly';
  name: string; duration_days: number; list_price: number | null; price: number | null;
  discount_percent: number; currency: string; coupon_code: string | null;
  is_best_selling: boolean; description: string | null; is_active: boolean;
}
export interface Subscription {
  id: string; user_id: string; plan: Plan; status: 'pending' | 'active' | 'cancelled' | 'expired';
  source: string; payment_reference: string | null; starts_at: string; expires_at: string; created_at: string;
}
export interface Instrument {
  id: string; symbol: string; trading_symbol: string; name: string | null; segment: Segment;
  exchange: string; instrument_type: string; lot_size: number; expiry_date: string | null;
  strike_price: string | null; option_type: string | null; underlying_symbol: string | null; logo_url: string | null;
}
export interface WatchlistItem {
  id: string; instrument_id: string; symbol: string; trading_symbol: string;
  name: string | null; exchange: string; segment: Segment; instrument_type: string;
  logo_url: string | null; expiry_date: string | null; strike_price: string | null;
  option_type: string | null; added_at: string;
}
export interface Watchlist {
  id: string; user_id: string; user_name: string; user_email: string;
  name: string; item_count: number; items: WatchlistItem[];
  created_at: string; updated_at: string;
}
export interface CallLeg {
  instrument_id: string; action: 'BUY' | 'SELL'; lots: number; entry_price: number;
  target_price: number | null; stop_loss: number | null;
}
export interface RACall {
  id: string; symbol: string; strategy: string; sentiment: string; segment?: Segment;
  status: string; approval_status: string; source: string; rationale: string | null;
  recommended_at: string; legs: Array<CallLeg & { instrument_type: string; expiry_date: string | null; current_price: number | null }>;
}

export interface ScannerAlgoRefresh {
  at?: string;
  scanners_refreshed?: number;
  scanner_attempts?: number;
  algos_run?: number;
  algos_failed?: number;
  algos_using_stale_snapshot?: number;
  skipped?: string;
  errors?: string[];
}

export interface InstrumentRefresh {
  at?: string;
  provider?: string;
  saved_or_updated?: number;
  active_by_segment?: Partial<Record<Segment, number>>;
  state?: string;
  error?: string;
}

@Injectable({ providedIn: 'root' })
export class AdminApi {
  readonly apiBaseUrl = signal('');
  readonly adminKey = signal('');
  private readonly adminName = 'portal-admin';

  constructor(private readonly http: HttpClient) {}

  async loadRuntimeConfig(): Promise<void> {
    // Angular copies src/assets/* to the site root when the asset input is `src/assets`.
    const config = await fetch('/runtime-config.json').then((response) => {
      if (!response.ok) throw new Error('Could not load portal API configuration.');
      return response.json() as Promise<{ apiBaseUrl: string }>;
    });
    this.apiBaseUrl.set(config.apiBaseUrl.replace(/\/$/, ''));
  }

  private headers(): HttpHeaders {
    return new HttpHeaders({ 'X-Admin-Key': this.adminKey(), 'X-Admin-Name': this.adminName });
  }
  private url(path: string): string { return `${this.apiBaseUrl()}${path}`; }

  plans(): Promise<Plan[]> {
    return firstValueFrom(this.http.get<Plan[]>(this.url('/ra/admin/subscription-plans'), { headers: this.headers() }));
  }
  updatePlan(id: string, body: Partial<Plan>): Promise<Plan> {
    return firstValueFrom(this.http.patch<Plan>(this.url(`/ra/admin/subscription-plans/${id}`), body, { headers: this.headers() }));
  }
  subscriptions(userId = ''): Promise<Subscription[]> {
    const params = userId ? new HttpParams().set('user_id', userId) : undefined;
    return firstValueFrom(this.http.get<Subscription[]>(this.url('/ra/admin/subscriptions'), { headers: this.headers(), params }));
  }
  grantSubscription(body: { user_id: string; plan_id: string; payment_reference?: string }): Promise<Subscription> {
    return firstValueFrom(this.http.post<Subscription>(this.url('/ra/admin/subscriptions'), body, { headers: this.headers() }));
  }
  updateSubscription(id: string, status: Subscription['status']): Promise<Subscription> {
    return firstValueFrom(this.http.patch<Subscription>(this.url(`/ra/admin/subscriptions/${id}`), { status }, { headers: this.headers() }));
  }
  searchInstruments(segment: Segment, search: string): Promise<{ data: Instrument[] }> {
    const params = new HttpParams().set('segment', segment).set('search', search).set('page_size', 20);
    return firstValueFrom(this.http.get<{ data: Instrument[] }>(this.url('/instruments/admin/search'), { headers: this.headers(), params }));
  }
  watchlists(search = '', page = 1): Promise<{ total: number; page: number; page_size: number; data: Watchlist[] }> {
    let params = new HttpParams().set('page_size', 100).set('page', page);
    if (search.trim()) params = params.set('search', search.trim());
    return firstValueFrom(this.http.get<{ total: number; page: number; page_size: number; data: Watchlist[] }>(this.url('/ra/admin/watchlists'), { headers: this.headers(), params }));
  }
  createWatchlist(user_id: string, name: string): Promise<Watchlist> {
    return firstValueFrom(this.http.post<Watchlist>(this.url('/ra/admin/watchlists'), { user_id, name }, { headers: this.headers() }));
  }
  renameWatchlist(id: string, name: string): Promise<Watchlist> {
    return firstValueFrom(this.http.patch<Watchlist>(this.url(`/ra/admin/watchlists/${id}`), { name }, { headers: this.headers() }));
  }
  deleteWatchlist(id: string): Promise<void> {
    return firstValueFrom(this.http.delete<void>(this.url(`/ra/admin/watchlists/${id}`), { headers: this.headers() }));
  }
  addWatchlistItem(id: string, instrument_id: string): Promise<unknown> {
    return firstValueFrom(this.http.post(this.url(`/ra/admin/watchlists/${id}/items`), { instrument_id }, { headers: this.headers() }));
  }
  removeWatchlistItem(id: string, instrument_id: string): Promise<unknown> {
    return firstValueFrom(this.http.delete(this.url(`/ra/admin/watchlists/${id}/items/${instrument_id}`), { headers: this.headers() }));
  }
  calls(approvalStatus: 'pending' | 'approved' | 'rejected' = 'pending'): Promise<{ data: RACall[]; total: number }> {
    const params = new HttpParams().set('approval_status', approvalStatus).set('page_size', 100);
    return firstValueFrom(this.http.get<{ data: RACall[]; total: number }>(this.url('/ra/admin/calls'), { headers: this.headers(), params }));
  }
  createCall(body: { segment: Segment; strategy: string; sentiment: string; symbol: string; logo_url?: string | null; time_horizon: string; rationale: string; legs: CallLeg[] }): Promise<RACall> {
    return firstValueFrom(this.http.post<RACall>(this.url('/ra/admin/create_ra'), body, { headers: this.headers() }));
  }
  approveCall(id: string): Promise<RACall> {
    return firstValueFrom(this.http.post<RACall>(this.url(`/ra/admin/calls/${id}/approve`), {}, { headers: this.headers() }));
  }
  rejectCall(id: string, reason: string): Promise<RACall> {
    return firstValueFrom(this.http.post<RACall>(this.url(`/ra/admin/calls/${id}/reject`), { reason }, { headers: this.headers() }));
  }
  refreshScannerAlgo(): Promise<ScannerAlgoRefresh> {
    return firstValueFrom(this.http.post<ScannerAlgoRefresh>(this.url('/ra/admin/scanner-algo/refresh'), {}, { headers: this.headers() }));
  }
  scannerAlgoStatus(): Promise<ScannerAlgoRefresh> {
    return firstValueFrom(this.http.get<ScannerAlgoRefresh>(this.url('/ra/admin/scanner-algo/status'), { headers: this.headers() }));
  }
  refreshInstruments(): Promise<InstrumentRefresh> {
    return firstValueFrom(this.http.post<InstrumentRefresh>(this.url('/ra/admin/instruments/refresh'), {}, { headers: this.headers() }));
  }
  instrumentRefreshStatus(): Promise<InstrumentRefresh> {
    return firstValueFrom(this.http.get<InstrumentRefresh>(this.url('/ra/admin/instruments/status'), { headers: this.headers() }));
  }
}
