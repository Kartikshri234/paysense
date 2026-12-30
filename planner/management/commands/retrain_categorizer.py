from django.core.management.base import BaseCommand
from planner.retrain import run_retrain_with_guard


class Command(BaseCommand):
    help = "Retrain the UPI merchant categorizer with user overrides and a regression guard."

    def handle(self, *args, **options):
        run = run_retrain_with_guard()
        status_label = "PROMOTED" if run.promoted else "BLOCKED"
        self.stdout.write(
            f"[{status_label}] {run.version} | val_f1={run.val_hybrid_f1:.4f} | "
            f"unseen_f1={run.unseen_hybrid_f1:.4f} | overrides={run.override_count} | {run.notes}"
        )
