import { Component, Input, OnChanges, signal } from "@angular/core";
import { FormsModule } from "@angular/forms";
import { AdminApi, Plan, Subscription } from "../admin-api.service";

interface PlanDraft {
  name: string;
  price: number | null;
  list_price: number | null;
  duration_days: number;
  discount_percent: number;
  description: string | null;
  is_active: boolean;
  is_best_selling: boolean;
}

@Component({
  selector: "admin-subscription-management",
  standalone: true,
  imports: [FormsModule],
  templateUrl: "./subscription-management.component.html",
  styleUrl: "./subscription-management.component.css",
})
export class SubscriptionManagementComponent implements OnChanges {
  @Input() connected = false;
  @Input() refreshVersion = 0;
  readonly busy = signal(false);
  readonly error = signal("");
  readonly notice = signal("");
  readonly plans = signal<Plan[]>([]);
  readonly subscriptions = signal<Subscription[]>([]);
  readonly editingPlanId = signal<string | null>(null);
  readonly planDraft = signal<PlanDraft | null>(null);
  userFilter = "";
  grantUserId = "";
  grantPlanId = "";
  grantReference = "";

  constructor(private readonly api: AdminApi) {}

  ngOnChanges(): void {
    if (this.connected) void this.reload();
  }
  async reload(): Promise<void> {
    await this.run(async () => {
      const [plans, subscriptions] = await Promise.all([
        this.api.plans(),
        this.api.subscriptions(this.userFilter.trim()),
      ]);
      this.plans.set(plans);
      this.subscriptions.set(subscriptions);
    });
  }

  async searchSubscriptions(): Promise<void> {
    await this.run(async () =>
      this.subscriptions.set(
        await this.api.subscriptions(this.userFilter.trim()),
      ),
    );
  }

  async savePlan(plan: Plan): Promise<void> {
    const draft = this.planDraft();
    if (!draft || this.editingPlanId() !== plan.id) return;
    if (draft.is_active && draft.price === null) {
      this.error.set("An active plan needs a price.");
      this.notice.set("");
      return;
    }
    if (draft.price !== null && draft.list_price !== null && draft.price > draft.list_price) {
      this.error.set("Price cannot be greater than list price.");
      this.notice.set("");
      return;
    }
    await this.run(async () => {
      const updated = await this.api.updatePlan(plan.id, draft);
      this.plans.update((rows) =>
        rows.map((row) => (row.id === updated.id ? updated : row)),
      );
      this.editingPlanId.set(null);
      this.planDraft.set(null);
      this.notice.set(`Saved ${updated.name}.`);
    });
  }

  async togglePlan(plan: Plan): Promise<void> {
    await this.run(async () => {
      const updated = await this.api.updatePlan(plan.id, {
        is_active: !plan.is_active,
      });
      this.plans.update((rows) =>
        rows.map((row) => (row.id === updated.id ? updated : row)),
      );
      this.notice.set(
        `${updated.name} is ${updated.is_active ? "active" : "inactive"}.`,
      );
    });
  }

  startEditing(plan: Plan): void {
    this.editingPlanId.set(plan.id);
    this.planDraft.set({
      name: plan.name,
      price: plan.price,
      list_price: plan.list_price,
      duration_days: plan.duration_days,
      discount_percent: plan.discount_percent,
      description: plan.description,
      is_active: plan.is_active,
      is_best_selling: plan.is_best_selling,
    });
    this.error.set("");
    this.notice.set("");
  }

  cancelEditing(): void {
    this.editingPlanId.set(null);
    this.planDraft.set(null);
    this.error.set("");
  }

  async grantSubscription(): Promise<void> {
    await this.run(async () => {
      await this.api.grantSubscription({
        user_id: this.grantUserId.trim(),
        plan_id: this.grantPlanId,
        ...(this.grantReference.trim()
          ? { payment_reference: this.grantReference.trim() }
          : {}),
      });
      this.grantUserId = "";
      this.grantReference = "";
      this.subscriptions.set(
        await this.api.subscriptions(this.userFilter.trim()),
      );
      this.notice.set("Subscription granted.");
    });
  }

  async changeSubscription(
    row: Subscription,
    status: Subscription["status"],
  ): Promise<void> {
    await this.run(async () => {
      await this.api.updateSubscription(row.id, status);
      this.subscriptions.set(
        await this.api.subscriptions(this.userFilter.trim()),
      );
      this.notice.set(`Subscription marked ${status}.`);
    });
  }

  async toggleSubscription(row: Subscription): Promise<void> {
    const nextStatus: Subscription["status"] =
      row.status === "active" ? "cancelled" : "active";
    await this.run(async () => {
      await this.api.updateSubscription(row.id, nextStatus);
      this.subscriptions.set(
        await this.api.subscriptions(this.userFilter.trim()),
      );
      this.notice.set(
        `Subscription access ${nextStatus === "active" ? "activated" : "deactivated"}.`,
      );
    });
  }

  accessLabel(status: Subscription["status"]): string {
    if (status === "cancelled") return "Inactive";
    return status.charAt(0).toUpperCase() + status.slice(1);
  }

  canReactivate(row: Subscription): boolean {
    return new Date(row.expires_at).getTime() > Date.now();
  }

  formatDate(value: string): string {
    return new Date(value).toLocaleDateString();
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
      this.error.set(
        typeof detail === "string"
          ? detail
          : error.message || "Subscription request failed.",
      );
    } finally {
      this.busy.set(false);
    }
  }
}
