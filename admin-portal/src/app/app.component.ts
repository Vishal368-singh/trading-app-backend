import { Component, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { AdminApi } from './admin-api.service';
import { SubscriptionManagementComponent } from './subscription-management/subscription-management.component';
import { RaCallManagementComponent } from './ra-call-management/ra-call-management.component';
import { DashboardComponent } from './dashboard/dashboard.component';
import { WatchlistManagementComponent } from './watchlist-management/watchlist-management.component';

@Component({
  selector: 'admin-root',
  standalone: true,
  imports: [FormsModule, SubscriptionManagementComponent, RaCallManagementComponent, DashboardComponent, WatchlistManagementComponent],
  templateUrl: './app.component.html',
})
export class AppComponent {
  readonly activeTab = signal<'home' | 'subscriptions' | 'calls' | 'watchlists'>('home');
  readonly connected = signal(false);
  readonly busy = signal(false);
  readonly notice = signal('');
  readonly error = signal('');
  readonly refreshVersion = signal(0);
  adminKeyInput = '';

  constructor(readonly api: AdminApi) {}

  get activeTitle(): string {
    switch (this.activeTab()) {
      case 'subscriptions': return 'Subscriptions';
      case 'calls': return 'Research calls';
      case 'watchlists': return 'Watchlists';
      default: return 'Operations overview';
    }
  }

  async connect(): Promise<void> {
    this.api.adminKey.set(this.adminKeyInput.trim());
    if (!this.api.adminKey()) return this.showError('Enter the RA admin API key.');
    this.busy.set(true);
    this.error.set('');
    try {
      await this.api.plans();
      this.connected.set(true);
      this.adminKeyInput = '';
      this.notice.set('Connected to the admin APIs.');
    } catch (cause) {
      this.api.adminKey.set('');
      this.showError(this.detail(cause));
    } finally {
      this.busy.set(false);
    }
  }

  disconnect(): void {
    this.api.adminKey.set('');
    this.connected.set(false);
    this.notice.set('Admin key cleared from this tab.');
  }

  refresh(): void {
    this.refreshVersion.update((value) => value + 1);
    this.notice.set('Refreshing current section.');
  }

  private showError(message: string): void { this.error.set(message); this.notice.set(''); }
  private detail(cause: unknown): string {
    const error = cause as { error?: { detail?: unknown }; message?: string };
    const detail = error.error?.detail;
    return typeof detail === 'string' ? detail : error.message || 'Request failed. Check the API URL and admin key.';
  }
}
