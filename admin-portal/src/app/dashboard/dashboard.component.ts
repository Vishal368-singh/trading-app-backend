import { Component, EventEmitter, Input, OnChanges, Output, signal } from '@angular/core';
import { AdminApi, Plan, RACall, ScannerAlgoRefresh, Subscription } from '../admin-api.service';

type AdminSection = 'subscriptions' | 'calls';
interface DayCount { label: string; count: number; height: number; }

@Component({
  selector: 'admin-dashboard',
  standalone: true,
  templateUrl: './dashboard.component.html',
  styleUrl: './dashboard.component.css',
})
export class DashboardComponent implements OnChanges {
  @Input() connected = false;
  @Input() refreshVersion = 0;
  @Output() navigate = new EventEmitter<AdminSection>();

  readonly loading = signal(false);
  readonly error = signal('');
  readonly calls = signal<RACall[]>([]);
  readonly plans = signal<Plan[]>([]);
  readonly subscriptions = signal<Subscription[]>([]);
  readonly scanner = signal<ScannerAlgoRefresh | null>(null);
  readonly chart = signal<DayCount[]>([]);

  constructor(private readonly api: AdminApi) {}

  ngOnChanges(): void { if (this.connected) void this.load(); }

  async load(): Promise<void> {
    if (!this.connected) return;
    this.loading.set(true);
    this.error.set('');
    try {
      const [pending, approved, rejected, plans, subscriptions, scanner] = await Promise.all([
        this.api.calls('pending'), this.api.calls('approved'), this.api.calls('rejected'),
        this.api.plans(), this.api.subscriptions(), this.api.scannerAlgoStatus(),
      ]);
      const allCalls = [...pending.data, ...approved.data, ...rejected.data];
      this.calls.set(allCalls);
      this.plans.set(plans);
      this.subscriptions.set(subscriptions);
      this.scanner.set(scanner);
      this.makeChart(allCalls);
    } catch (cause) {
      const error = cause as { error?: { detail?: unknown }; message?: string };
      this.error.set(typeof error.error?.detail === 'string' ? error.error.detail : error.message || 'Dashboard data could not be loaded.');
    } finally { this.loading.set(false); }
  }

  async refreshResearch(): Promise<void> {
    this.loading.set(true);
    this.error.set('');
    try {
      this.scanner.set(await this.api.refreshScannerAlgo());
      await this.load();
    } catch (cause) {
      const error = cause as { error?: { detail?: unknown }; message?: string };
      this.error.set(typeof error.error?.detail === 'string' ? error.error.detail : error.message || 'Scanner/algo refresh failed.');
    } finally { this.loading.set(false); }
  }

  countSegment(segment: string): number { return this.calls().filter((call) => call.segment === segment).length; }
  countApproval(status: string): number { return this.calls().filter((call) => call.approval_status === status).length; }
  get activePlans(): number { return this.plans().filter((plan) => plan.is_active).length; }
  get activeSubscriptions(): number { return this.subscriptions().filter((row) => row.status === 'active').length; }
  get scannerState(): string {
    const status = this.scanner();
    if (!status || !status.at) return 'Awaiting first run';
    return status.errors?.length ? 'Needs attention' : 'Latest run complete';
  }
  get refreshTime(): string {
    const value = this.scanner()?.at;
    return value ? new Date(value).toLocaleString() : 'No refresh recorded';
  }

  private makeChart(calls: RACall[]): void {
    const now = new Date();
    const entries = Array.from({ length: 7 }, (_, index) => {
      const day = new Date(now);
      day.setDate(now.getDate() - (6 - index));
      const key = day.toDateString();
      return { label: day.toLocaleDateString(undefined, { weekday: 'short' }), count: calls.filter((call) => new Date(call.recommended_at).toDateString() === key).length };
    });
    const max = Math.max(1, ...entries.map((entry) => entry.count));
    this.chart.set(entries.map((entry) => ({ ...entry, height: entry.count ? Math.max(12, Math.round(entry.count / max * 100)) : 4 })));
  }
}
