import { Component, Input, OnChanges, SimpleChanges, signal } from "@angular/core";
import { FormsModule } from "@angular/forms";
import {
  AdminApi,
  CallLeg,
  Instrument,
  InstrumentRefresh,
  RACall,
  ScannerAlgoRefresh,
  Segment,
} from "../admin-api.service";

@Component({
  selector: "admin-ra-call-management",
  standalone: true,
  imports: [FormsModule],
  templateUrl: "./ra-call-management.component.html",
  styleUrl: "./ra-call-management.component.css",
})
export class RaCallManagementComponent implements OnChanges {
  @Input() connected = false;
  @Input() refreshVersion = 0;
  readonly busy = signal(false);
  readonly error = signal("");
  readonly notice = signal("");
  readonly calls = signal<RACall[]>([]);
  readonly instruments = signal<Instrument[]>([]);
  readonly lastRefresh = signal<ScannerAlgoRefresh | null>(null);
  readonly lastInstrumentRefresh = signal<InstrumentRefresh | null>(null);
  readonly hasCreatedCall = signal(false);
  callFilter: "pending" | "approved" | "rejected" = "pending";
  segment: Segment = "EQUITY";
  instrumentSearch = "";
  selectedInstrument: Instrument | null = null;
  strategy = "";
  sentiment: "bullish" | "bearish" | "neutral" = "bullish";
  timeHorizon = "Intraday";
  rationale = "";
  action: "BUY" | "SELL" = "BUY";
  lots = 1;
  entryPrice: number | null = null;
  targetPrice: number | null = null;
  stopLoss: number | null = null;

  constructor(private readonly api: AdminApi) {}

  ngOnChanges(changes: SimpleChanges): void {
    if (!this.connected) return;
    if (changes["refreshVersion"] && !changes["refreshVersion"].firstChange) {
      void this.refreshResearch();
    } else if (changes["connected"]?.currentValue) {
      void this.loadCalls();
      void this.loadRefreshStatus();
      void this.loadInstrumentRefreshStatus();
    }
  }

  async loadCalls(): Promise<void> {
    await this.run(async () =>
      this.calls.set((await this.api.calls(this.callFilter)).data),
    );
  }

  async loadRefreshStatus(): Promise<void> {
    await this.run(async () =>
      this.lastRefresh.set(await this.api.scannerAlgoStatus()),
    );
  }

  async loadInstrumentRefreshStatus(): Promise<void> {
    await this.run(async () =>
      this.lastInstrumentRefresh.set(await this.api.instrumentRefreshStatus()),
    );
  }

  async refreshInstrumentMaster(): Promise<void> {
    await this.run(async () => {
      const result = await this.api.refreshInstruments();
      this.lastInstrumentRefresh.set(result);
      if (this.instrumentSearch.trim()) await this.search();
      const counts = Object.entries(result.active_by_segment ?? {})
        .map(([segment, count]) => `${segment} ${count ?? 0}`)
        .join(' · ');
      this.notice.set(
        `Instrument catalog refreshed: ${result.saved_or_updated ?? 0} saved or updated${counts ? ` (${counts})` : ''}.`,
      );
    });
  }

  async refreshResearch(): Promise<void> {
    await this.run(async () => {
      const result = await this.api.refreshScannerAlgo();
      this.lastRefresh.set(result);
      this.calls.set((await this.api.calls(this.callFilter)).data);
      if (result.skipped) {
        this.notice.set(`Refresh skipped: ${result.skipped}.`);
        return;
      }
      const stale = result.algos_using_stale_snapshot ?? 0;
      const errors = result.errors?.length ?? 0;
      this.notice.set(
        `Scanner refresh: ${result.scanners_refreshed ?? 0}; algo runs: ${result.algos_run ?? 0}; stale snapshots: ${stale}; errors: ${errors}.`,
      );
      if (errors) {
        this.error.set(result.errors?.[0] ?? "Scanner refresh reported an error.");
      }
    });
  }

  async search(): Promise<void> {
    if (!this.instrumentSearch.trim())
      return this.showError("Enter a symbol or contract to search.");
    await this.run(async () => {
      this.instruments.set(
        (
          await this.api.searchInstruments(
            this.segment,
            this.instrumentSearch.trim(),
          )
        ).data,
      );
      this.selectedInstrument = null;
      this.notice.set(`${this.instruments().length} matching instruments.`);
    });
  }

  chooseInstrument(item: Instrument): void {
    this.selectedInstrument = item;
    this.segment = item.segment;
    this.instrumentSearch = item.trading_symbol;
    this.instruments.set([]);
  }

  async createCall(): Promise<void> {
    const instrument = this.selectedInstrument;
    if (!instrument)
      return this.showError("Search and select an instrument first.");
    if (this.entryPrice === null)
      return this.showError("Enter an entry price.");
    const leg: CallLeg = {
      instrument_id: instrument.id,
      action: this.action,
      lots: Number(this.lots),
      entry_price: Number(this.entryPrice),
      target_price: this.targetPrice,
      stop_loss: this.stopLoss,
    };
    await this.run(async () => {
      await this.api.createCall({
        segment: instrument.segment,
        strategy: this.strategy.trim(),
        sentiment: this.sentiment,
        symbol: instrument.underlying_symbol || instrument.symbol,
        logo_url: instrument.logo_url,
        time_horizon: this.timeHorizon.trim(),
        rationale: this.rationale.trim(),
        legs: [leg],
      });
      this.hasCreatedCall.set(true);
      this.callFilter = "pending";
      this.calls.set((await this.api.calls(this.callFilter)).data);
      this.notice.set(
        "RA call created. Update the instrument or prices and submit another call when ready.",
      );
    });
  }

  async approve(call: RACall): Promise<void> {
    await this.run(async () => {
      await this.api.approveCall(call.id);
      this.calls.set((await this.api.calls(this.callFilter)).data);
      this.notice.set(`${call.symbol} approved.`);
    });
  }

  async reject(call: RACall): Promise<void> {
    const reason = window.prompt(`Reason for rejecting ${call.symbol}?`) ?? "";
    if (!reason.trim()) return;
    await this.run(async () => {
      await this.api.rejectCall(call.id, reason.trim());
      this.calls.set((await this.api.calls(this.callFilter)).data);
      this.notice.set(`${call.symbol} rejected.`);
    });
  }

  formatDate(value: string): string {
    return new Date(value).toLocaleDateString();
  }

  private showError(message: string): void {
    this.error.set(message);
    this.notice.set("");
  }
  private async run(action: () => Promise<void>): Promise<void> {
    this.busy.set(true);
    this.error.set("");
    this.notice.set("");
    try {
      await action();
    } catch (cause) {
      const error = cause as { error?: { detail?: unknown }; message?: string };
      const detail = error.error?.detail;
      this.showError(
        typeof detail === "string"
          ? detail
          : error.message || "RA call request failed.",
      );
    } finally {
      this.busy.set(false);
    }
  }
}
