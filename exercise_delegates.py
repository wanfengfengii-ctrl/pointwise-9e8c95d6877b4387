import unittest

from dispatch.http_client import PlaybackClient, TransportUnknown
from service_core import BusinessError
from tests.support import VenueTestCase, members


class ListeningScene(VenueTestCase):
    def start_scene(self, limited):
        self.desk.freeze("S", [{"beat": 0, "text": "看银幕"}])
        for listener in "ABC":
            self.desk.set_group("S", listener, members(listener))
        if limited:
            self.desk.enable_delegates("S", 1, {"甲": ["A", "B"], "乙": ["A", "C"]})
        tasks = {}
        for listener in "ABC":
            dispatch_id = "D" + listener
            self.desk.submit("S", 1, dispatch_id, listener)
            tasks[listener] = self.desk.list_tasks("S", dispatch_id)[0].payload()
        first = self.desk.deliver("S", "DA", "A")
        self.assertEqual(first["sequence"], 1)
        return first, tasks

    def assert_status(self, status, operation, *args):
        with self.assertRaises(BusinessError) as caught:
            operation(*args)
        self.assertEqual(caught.exception.status, status)


class FrozenControl(ListeningScene):
    def test_ordinary_late_order_still_plays(self):
        _, tasks = self.start_scene(limited=False)
        second = self.direct.send_task(tasks["B"])
        self.assertEqual((second["listener"], second["sequence"]), ("B", 2))
        self.assertEqual(self.desk.get_order("S", "DB").pending, ("B",))
        self.assertEqual(self.desk.recover("S", "DB", "B"), second)
        rejected = self.business_error("pending_listeners", self.desk.close_screening, "S")
        self.assertEqual(rejected.details, {"DC": ("C",)})
        third = self.desk.deliver("S", "DC", "C")
        self.assertEqual(third["sequence"], 3)
        book = self.desk.close_screening("S")
        self.assertEqual([(r.sequence, r.listener) for r in book.records], [(1, "A"), (2, "B"), (3, "C")])


class LimitedListening(ListeningScene):
    def test_assignment_wins_and_late_order_cannot_play(self):
        first, tasks = self.start_scene(limited=True)
        assigned = self.desk.assign_delegate("S", "P", "甲", 1)
        self.reopen()
        self.assertEqual(self.desk.get_delegate_assignment("S", "P"), assigned)
        self.assertEqual(self.desk.assign_delegate("S", "P", "甲", 1), assigned)
        self.assert_status(409, self.desk.assign_delegate, "S", "P", "乙", 1)
        self.assert_status(409, self.direct.send_task, tasks["B"])
        self.assertIsNone(self.direct.fetch_task_receipt("S", "DB", "B"))
        self.assertEqual(self.direct.send_task(tasks["A"]), first)
        second = self.direct.send_task(tasks["C"])
        self.assertEqual(second["sequence"], 2)
        self.assertEqual(self.desk.recover("S", "DC", "C"), second)
        order = self.desk.get_order("S", "DB")
        self.assertTrue(order.not_played["B"])
        self.assertTrue(order.complete)
        book = self.desk.close_screening("S")
        self.assertEqual(book.delegates, {"甲": first, "乙": second})
        self.reopen()
        self.assertEqual(self.desk.get_book(book.book_id).delegates, book.delegates)

    def test_unreported_playback_wins_over_assignment(self):
        first, tasks = self.start_scene(limited=True)
        self.relay.next_post = "after"
        via_relay = PlaybackClient(self.relay.server_port)
        with self.assertRaises(TransportUnknown):
            via_relay.send_task(tasks["B"])
        second = self.direct.fetch_task_receipt("S", "DB", "B")
        self.assertIsNotNone(second)
        self.assertEqual(second["sequence"], 2)
        self.assertEqual(self.desk.get_order("S", "DB").pending, ("B",))
        self.assert_status(409, self.desk.assign_delegate, "S", "P", "甲", 1)
        self.assert_status(409, self.desk.close_screening, "S")
        self.assertEqual(self.desk.recover("S", "DB", "B"), second)
        self.assertEqual(self.desk.close_screening("S").delegates, {"甲": second, "乙": first})

    def test_uncontested_playback_during_desk_restart(self):
        first, tasks = self.start_scene(limited=True)
        self.relay.next_post = "after"
        try:
            self.desk.assign_delegate("S", "P", "甲", 1)
        except TransportUnknown:
            pass
        except BusinessError as error:
            self.assertEqual(error.status, 202)
        self.desk.close()
        self.desk = None
        second = self.direct.send_task(tasks["C"])
        self.assertEqual(second["sequence"], 2)
        self.reopen()
        self.desk.assign_delegate("S", "P", "甲", 1)
        self.assertEqual(self.desk.recover("S", "DC", "C"), second)
        self.assertEqual(self.desk.close_screening("S").delegates, {"甲": first, "乙": second})


if __name__ == "__main__":
    unittest.main(verbosity=2)
