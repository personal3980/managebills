from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import call, patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase

from ledger.management.commands import bootstrap_books, prepare_docker_seed
from ledger.models import Plan


class DockerBootstrapTests(SimpleTestCase):
    def test_only_an_empty_database_gets_sample_plans(self):
        with (
            patch.object(bootstrap_books, "connection") as db,
            patch.object(bootstrap_books, "call_command") as run,
            patch.object(Plan.objects, "exists", return_value=False),
        ):
            db.introspection.table_names.side_effect = [[], ["ledger_plan"]]
            call_command("bootstrap_books")
            call_command("bootstrap_books")
        migrate = call("migrate", interactive=False)
        self.assertEqual(run.call_args_list, [migrate, call("seed_test_plans"), migrate])

    def test_existing_catalog_is_preserved_after_migration(self):
        with (
            patch.object(bootstrap_books, "connection") as db,
            patch.object(bootstrap_books, "call_command") as run,
            patch.object(Plan.objects, "exists", return_value=True),
        ):
            db.introspection.table_names.return_value = []
            call_command("bootstrap_books")
        run.assert_called_once_with("migrate", interactive=False)

    def test_failed_export_leaves_no_seed_and_success_cannot_be_overwritten(self):
        def snapshot(folder):
            target = folder / "backup.sql.enc"
            target.write_text("SELECT 1;")
            return target

        with (
            TemporaryDirectory() as root,
            self.settings(BASE_DIR=Path(root)),
            patch.object(prepare_docker_seed, "export") as export,
        ):
            seed = Path(root) / "var/docker-seed/mysql/initial.sql.enc"
            export.side_effect = OSError
            with self.assertRaises(CommandError):
                call_command("prepare_docker_seed")
            self.assertFalse(seed.exists())

            export.side_effect = snapshot
            call_command("prepare_docker_seed")
            with self.assertRaisesMessage(CommandError, "Refusing to overwrite"):
                call_command("prepare_docker_seed")
            self.assertEqual(export.call_count, 2)
            self.assertEqual(seed.read_text(), "SELECT 1;")


class LaunchStatusTests(TestCase):
    def test_status_only_counts_test_plans_and_never_seeds(self):
        Plan.objects.create(name="Normal", price=100)
        for count in (0, 1):
            out = StringIO()
            call_command("bootstrap_books", "--status", stdout=out)
            self.assertIn(f"Test plans in MySQL: {count}", out.getvalue())
            self.assertEqual(Plan.objects.count(), count + 1)
            if not count:
                Plan.objects.create(name="Example", price=100, test_only=True)
