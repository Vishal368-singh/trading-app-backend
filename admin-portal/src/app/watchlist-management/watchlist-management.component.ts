import { Component, Input, OnChanges, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { AdminApi, Instrument, Segment, Watchlist } from '../admin-api.service';

@Component({
  selector: 'admin-watchlist-management',
  standalone: true,
  imports: [FormsModule],
  templateUrl: './watchlist-management.component.html',
  styleUrl: './watchlist-management.component.css',
})
export class WatchlistManagementComponent implements OnChanges {
  @Input() connected = false;
  @Input() refreshVersion = 0;
  readonly busy = signal(false);
  readonly error = signal('');
  readonly notice = signal('');
  readonly watchlists = signal<Watchlist[]>([]);
  readonly total = signal(0);
  readonly page = signal(1);
  readonly instruments = signal<Instrument[]>([]);
  readonly managingId = signal<string | null>(null);
  searchText = '';
  createUserId = '';
  createName = '';
  instrumentSearch = '';
  segment: Segment = 'EQUITY';

  constructor(private readonly api: AdminApi) {}

  ngOnChanges(): void {
    if (this.connected) void this.reload();
  }

  async reload(): Promise<void> {
    await this.run(async () => {
      const result = await this.api.watchlists(this.searchText, this.page());
      this.watchlists.set(result.data);
      this.total.set(result.total);
    });
  }

  async changePage(page: number): Promise<void> {
    this.page.set(page);
    await this.reload();
  }

  pageCount(): number { return Math.max(1, Math.ceil(this.total() / 100)); }

  async search(): Promise<void> {
    this.page.set(1);
    await this.reload();
  }

  async createForUser(): Promise<void> {
    await this.run(async () => {
      await this.api.createWatchlist(this.createUserId.trim(), this.createName.trim());
      this.createUserId = '';
      this.createName = '';
      this.page.set(1);
      await this.reloadAfterMutation();
      this.notice.set('Watchlist created for the user.');
    });
  }

  async rename(row: Watchlist): Promise<void> {
    const name = window.prompt(`Rename watchlist for ${row.user_email}:`, row.name);
    if (name === null || !name.trim() || name.trim() === row.name) return;
    await this.run(async () => {
      await this.api.renameWatchlist(row.id, name.trim());
      await this.reloadAfterMutation();
      this.notice.set('Watchlist renamed.');
    });
  }

  async remove(row: Watchlist): Promise<void> {
    if (!window.confirm(`Delete “${row.name}” and its ${row.item_count} instrument(s) for ${row.user_email}?`)) return;
    await this.run(async () => {
      await this.api.deleteWatchlist(row.id);
      await this.reloadAfterMutation();
      if (this.managingId() === row.id) this.managingId.set(null);
      this.notice.set('Watchlist and its items deleted.');
    });
  }

  manage(row: Watchlist): void {
    this.managingId.set(this.managingId() === row.id ? null : row.id);
    this.instruments.set([]);
  }

  async searchInstruments(): Promise<void> {
    if (!this.instrumentSearch.trim()) return this.showError('Enter a symbol or contract to search.');
    await this.run(async () => {
      this.instruments.set((await this.api.searchInstruments(this.segment, this.instrumentSearch.trim())).data);
    });
  }

  async addItem(row: Watchlist, instrument: Instrument): Promise<void> {
    await this.run(async () => {
      await this.api.addWatchlistItem(row.id, instrument.id);
      await this.reloadAfterMutation();
      this.instruments.set([]);
      this.notice.set(`${instrument.trading_symbol} added to ${row.name}.`);
    });
  }

  async removeItem(row: Watchlist, instrumentId: string, symbol: string): Promise<void> {
    await this.run(async () => {
      await this.api.removeWatchlistItem(row.id, instrumentId);
      await this.reloadAfterMutation();
      this.notice.set(`${symbol} removed from ${row.name}.`);
    });
  }

  private showError(message: string): void { this.error.set(message); this.notice.set(''); }
  private async reloadAfterMutation(): Promise<void> {
    const result = await this.api.watchlists(this.searchText, this.page());
    this.watchlists.set(result.data);
    this.total.set(result.total);
  }
  private async run(action: () => Promise<void>): Promise<void> {
    this.busy.set(true);
    this.error.set('');
    this.notice.set('');
    try {
      await action();
    } catch (cause) {
      const error = cause as { error?: { detail?: unknown }; message?: string };
      const detail = error.error?.detail;
      this.showError(typeof detail === 'string' ? detail : error.message || 'Watchlist request failed.');
    } finally {
      this.busy.set(false);
    }
  }
}
