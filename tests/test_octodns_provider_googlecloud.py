#
#
#

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from time import sleep
from unittest import TestCase, skipIf
from unittest.mock import Mock, PropertyMock, patch

from google.auth.credentials import AnonymousCredentials
from google.cloud import dns as gcloud_dns

from octodns.provider import ProviderException, SupportsException
from octodns.provider.base import BaseProvider, Plan
from octodns.record import Create, Delete, Record, Update
from octodns.zone import Zone

from octodns_googlecloud import (
    GoogleCloudProvider,
    _batched_iterator,
    add_trailing_dot,
)

# Released octoDNS core doesn't have DNSSEC support yet
octodns_supports_dnssec = hasattr(BaseProvider, '_dnssec_state')

zone = Zone(name='unit.tests.', sub_zones=[])
octo_records = []
octo_records.append(
    Record.new(
        zone, '', {'ttl': 0, 'type': 'A', 'values': ['1.2.3.4', '10.10.10.10']}
    )
)
octo_records.append(
    Record.new(
        zone, 'a', {'ttl': 1, 'type': 'A', 'values': ['1.2.3.4', '1.1.1.1']}
    )
)
octo_records.append(
    Record.new(zone, 'aa', {'ttl': 9001, 'type': 'A', 'values': ['1.2.4.3']})
)
octo_records.append(
    Record.new(zone, 'aaa', {'ttl': 2, 'type': 'A', 'values': ['1.1.1.3']})
)
octo_records.append(
    Record.new(
        zone, 'cname', {'ttl': 3, 'type': 'CNAME', 'value': 'a.unit.tests.'}
    )
)
octo_records.append(
    Record.new(zone, '', {'ttl': 3, 'type': 'ALIAS', 'value': 'a.unit.tests.'})
)
octo_records.append(
    Record.new(
        zone,
        'mx1',
        {
            'ttl': 3,
            'type': 'MX',
            'values': [
                {'priority': 10, 'value': 'mx1.unit.tests.'},
                {'priority': 20, 'value': 'mx2.unit.tests.'},
            ],
        },
    )
)
octo_records.append(
    Record.new(
        zone,
        'mx2',
        {
            'ttl': 3,
            'type': 'MX',
            'values': [{'priority': 10, 'value': 'mx1.unit.tests.'}],
        },
    )
)
octo_records.append(
    Record.new(
        zone,
        '',
        {
            'ttl': 4,
            'type': 'NS',
            'values': ['ns1.unit.tests.', 'ns2.unit.tests.'],
        },
    )
)
octo_records.append(
    Record.new(
        zone, 'foo', {'ttl': 5, 'type': 'NS', 'value': 'ns1.unit.tests.'}
    )
)
octo_records.append(
    Record.new(
        zone,
        '_srv._tcp',
        {
            'ttl': 6,
            'type': 'SRV',
            'values': [
                {
                    'priority': 10,
                    'weight': 20,
                    'port': 30,
                    'target': 'foo-1.unit.tests.',
                },
                {
                    'priority': 12,
                    'weight': 30,
                    'port': 30,
                    'target': 'foo-2.unit.tests.',
                },
            ],
        },
    )
)
octo_records.append(
    Record.new(
        zone,
        '_srv2._tcp',
        {
            'ttl': 7,
            'type': 'SRV',
            'values': [
                {
                    'priority': 12,
                    'weight': 17,
                    'port': 1,
                    'target': 'srvfoo.unit.tests.',
                }
            ],
        },
    )
)
octo_records.append(
    Record.new(
        zone, 'txt1', {'ttl': 8, 'type': 'TXT', 'value': 'txt singleton test'}
    )
)
octo_records.append(
    Record.new(
        zone,
        'txt2',
        {
            'ttl': 9,
            'type': 'TXT',
            'values': ['txt multiple test', 'txt multiple test 2'],
        },
    )
)
octo_records.append(
    Record.new(
        zone,
        'naptr',
        {
            'ttl': 9,
            'type': 'NAPTR',
            'values': [
                {
                    'order': 100,
                    'preference': 10,
                    'flags': 'S',
                    'service': 'SIP+D2U',
                    'regexp': "!^.*$!sip:customer-service@unit.tests!",
                    'replacement': '_sip._udp.unit.tests.',
                }
            ],
        },
    )
)
octo_records.append(
    Record.new(
        zone,
        'caa',
        {
            'ttl': 9,
            'type': 'CAA',
            'value': {'flags': 0, 'tag': 'issue', 'value': 'ca.unit.tests'},
        },
    )
)
octo_records.append(
    Record.new(
        zone,
        'ds',
        {
            'ttl': 9,
            'type': 'DS',
            'values': [
                {
                    'key_tag': 0,
                    'algorithm': 1,
                    'digest_type': 2,
                    'digest': 'abcdef0123456',
                },
                {
                    'key_tag': 1,
                    'algorithm': 2,
                    'digest_type': 3,
                    'digest': '0123456abcdef',
                },
            ],
        },
    )
)
for record in octo_records:
    zone.add_record(record)

# This is the format which the google API likes.
resource_record_sets = [
    ('unit.tests.', u'A', 0, [u'1.2.3.4', u'10.10.10.10']),
    (u'a.unit.tests.', u'A', 1, [u'1.1.1.1', u'1.2.3.4']),
    (u'aa.unit.tests.', u'A', 9001, [u'1.2.4.3']),
    (u'aaa.unit.tests.', u'A', 2, [u'1.1.1.3']),
    (u'unit.tests.', u'ALIAS', 3, [u'a.unit.tests.']),
    (u'cname.unit.tests.', u'CNAME', 3, [u'a.unit.tests.']),
    (
        u'mx1.unit.tests.',
        u'MX',
        3,
        [u'10 mx1.unit.tests.', u'20 mx2.unit.tests.'],
    ),
    (u'mx2.unit.tests.', u'MX', 3, [u'10 mx1.unit.tests.']),
    ('unit.tests.', u'NS', 4, [u'ns1.unit.tests.', u'ns2.unit.tests.']),
    (u'foo.unit.tests.', u'NS', 5, [u'ns1.unit.tests.']),
    (
        u'_srv._tcp.unit.tests.',
        u'SRV',
        6,
        [u'10 20 30 foo-1.unit.tests.', u'12 30 30 foo-2.unit.tests.'],
    ),
    (u'_srv2._tcp.unit.tests.', u'SRV', 7, [u'12 17 1 srvfoo.unit.tests.']),
    (u'txt1.unit.tests.', u'TXT', 8, [u'txt singleton test']),
    (
        u'txt2.unit.tests.',
        u'TXT',
        9,
        [u'txt multiple test', u'txt multiple test 2'],
    ),
    (
        u'naptr.unit.tests.',
        u'NAPTR',
        9,
        [
            u'100 10 "S" "SIP+D2U" "!^.*$!sip:customer-service@unit.tests!"'
            u' _sip._udp.unit.tests.'
        ],
    ),
    (u'caa.unit.tests.', u'CAA', 9, [u'0 issue ca.unit.tests']),
    (
        u'ds.unit.tests.',
        u'DS',
        9,
        [u'0 1 2 abcdef0123456', '1 2 3 0123456abcdef'],
    ),
]


class DummyResourceRecordSet:
    def __init__(self, record_name, record_type, ttl, rrdatas):
        self.name = record_name
        self.record_type = record_type
        self.ttl = ttl
        self.rrdatas = rrdatas

    def __eq__(self, other):
        try:
            return (
                self.name == other.name
                and self.record_type == other.record_type
                and self.ttl == other.ttl
                and sorted(self.rrdatas) == sorted(other.rrdatas)
            )
        except:
            return False

    def __repr__(self):
        return f"{self.name} {self.record_type} {self.ttl} {self.rrdatas}"

    def __hash__(self):
        return hash(repr(self))


class DummyGoogleCloudZone:
    def __init__(self, dns_name, name="", properties={"visibility": "public"}):
        self.dns_name = dns_name
        self.name = name
        self._properties = properties

    def resource_record_set(self, name, record_type, ttl, rrdatas):
        return DummyResourceRecordSet(name, record_type, ttl, rrdatas)

    def list_resource_record_sets(
        self, max_results=None, page_token=None, client=None
    ):
        pass

    def create(self, client=None):
        pass


class DummyIterator:
    """Returns a mock DummyIterator object to use in testing.
    This is because API calls for google cloud DNS, if paged, contains a
    "next_page_token", which can be used to grab a subsequent
    iterator with more results.

        :type return: DummyIterator
    """

    def __init__(self, list_of_stuff, page_token=None):
        self.iterable = iter(list_of_stuff)
        self.next_page_token = page_token

    def __iter__(self):
        return self

    # python2
    def next(self):
        return next(self.iterable)

    # python3
    def __next__(self):
        return next(self.iterable)


class TestGoogleCloudProvider(TestCase):
    def test_trailing_dot(self):
        self.assertEqual(add_trailing_dot('unit.tests'), 'unit.tests.')
        self.assertEqual(add_trailing_dot('unit.tests.'), 'unit.tests.')

    @patch('octodns_googlecloud.dns')
    def _get_provider(*args):
        '''Returns a mock GoogleCloudProvider object to use in testing.

        :type return: GoogleCloudProvider
        '''
        return GoogleCloudProvider(id=1, project="mock")

    @patch('octodns_googlecloud.dns')
    def _get_private_provider(*args):
        '''
        Returns a mock GoogleCloudProvider object to use in testing.

        :type return: GoogleCloudProvider
        '''
        return GoogleCloudProvider(id=1, project="mock", private=True)

    @patch('octodns_googlecloud.dns')
    def _get_public_provider(*args):
        '''
        Returns a mock GoogleCloudProvider object to use in testing.

        :type return: GoogleCloudProvider
        '''
        return GoogleCloudProvider(id=1, project="mock", private=False)

    @patch('octodns_googlecloud.dns')
    def test___init__(self, *_):
        self.assertIsInstance(
            GoogleCloudProvider(
                id=1, credentials_file="test", project="unit test"
            ),
            BaseProvider,
        )

        self.assertIsInstance(GoogleCloudProvider(id=1), BaseProvider)

    @patch('octodns_googlecloud.time.sleep')
    @patch('octodns_googlecloud.dns')
    def test__apply(self, *_):
        class DummyDesired:
            def __init__(self, name, changes):
                self.name = self.decoded_name = name
                self.changes = changes

        apply_z = Zone("unit.tests.", [])
        create_r = Record.new(
            apply_z,
            '',
            {'ttl': 0, 'type': 'A', 'values': ['1.2.3.4', '10.10.10.10']},
        )
        delete_r = Record.new(
            apply_z,
            'a',
            {'ttl': 1, 'type': 'A', 'values': ['1.2.3.4', '1.1.1.1']},
        )
        update_existing_r = Record.new(
            apply_z, 'aa', {'ttl': 9001, 'type': 'A', 'values': ['1.2.4.3']}
        )
        update_new_r = Record.new(
            apply_z, 'aa', {'ttl': 666, 'type': 'A', 'values': ['1.4.3.2']}
        )

        gcloud_zone_mock = DummyGoogleCloudZone("unit.tests.", "unit-tests")
        status_mock = Mock()
        return_values_for_status = iter(["pending"] * 11 + ['done', 'done'])
        type(status_mock).status = PropertyMock(
            side_effect=lambda: next(return_values_for_status)
        )
        gcloud_zone_mock.changes = Mock(return_value=status_mock)

        provider = self._get_provider()
        provider.gcloud_client = Mock()
        provider._gcloud_zones = {"unit.tests.": gcloud_zone_mock}
        provider._gcloud_zones_records = {
            "unit.tests.": [
                DummyResourceRecordSet('unit.tests.', 'A', 0, ['1.2.3.4']),
                # Two records with the same name but different types to test
                # GoogleCloudProvider._get_record_gcloud_value()
                DummyResourceRecordSet(
                    'aa.unit.tests.', 'TXT', 60, ['octodns=xxxx']
                ),
                DummyResourceRecordSet('aa.unit.tests.', 'A', 60, ['1.2.4.3']),
            ]
        }
        desired = Mock()
        desired.name = "unit.tests."
        changes = []
        changes.append(Create(create_r))
        changes.append(Delete(delete_r))
        changes.append(Update(existing=update_existing_r, new=update_new_r))

        existing = Zone('unit.tests.', [])
        existing.add_record(update_existing_r)
        existing.add_record(delete_r)
        provider.apply(
            Plan(
                existing=existing, desired=desired, changes=changes, exists=True
            )
        )

        calls_mock = gcloud_zone_mock.changes.return_value
        mocked_calls = []
        for mock_call in calls_mock.add_record_set.mock_calls:
            mocked_calls.append(mock_call[1][0])

        self.assertEqual(
            mocked_calls,
            [
                DummyResourceRecordSet(
                    'unit.tests.', 'A', 0, ['1.2.3.4', '10.10.10.10']
                ),
                DummyResourceRecordSet('aa.unit.tests.', 'A', 666, ['1.4.3.2']),
            ],
        )

        mocked_calls2 = []
        for mock_call in calls_mock.delete_record_set.mock_calls:
            mocked_calls2.append(mock_call[1][0])

        self.assertEqual(
            mocked_calls2,
            [
                DummyResourceRecordSet(
                    'a.unit.tests.', 'A', 1, ['1.2.3.4', '1.1.1.1']
                ),
                DummyResourceRecordSet(
                    'aa.unit.tests.', 'A', 9001, ['1.2.4.3']
                ),
            ],
        )

        type(status_mock).status = "pending"

        with self.assertRaises(RuntimeError):
            existing = Zone('unit.tests.', [])
            existing.add_record(update_existing_r)
            existing.add_record(delete_r)
            provider.apply(
                Plan(
                    existing=existing,
                    desired=desired,
                    changes=changes,
                    exists=True,
                )
            )

        unsupported_change = Mock()
        unsupported_change.__len__ = Mock(return_value=1)
        type_mock = Mock()
        type_mock._type = "A"
        unsupported_change.record = type_mock

        mock_plan = Mock()
        type(mock_plan).desired = PropertyMock(
            return_value=DummyDesired("dummy name", [])
        )
        type(mock_plan).changes = [unsupported_change]

        with self.assertRaises(RuntimeError):
            provider.apply(mock_plan)

    def test__get_gcloud_client(self):
        provider = self._get_provider()

        self.assertIsInstance(provider, GoogleCloudProvider)

    @patch('octodns_googlecloud.dns')
    def test_populate(self, _):
        def _get_mock_zones(page_token=None):
            if not page_token:
                return DummyIterator(
                    [DummyGoogleCloudZone('example.com.')],
                    page_token="MOCK_PAGE_TOKEN",
                )
            elif page_token == "MOCK_PAGE_TOKEN":
                return DummyIterator(
                    [DummyGoogleCloudZone('example2.com.')],
                    page_token="MOCK_PAGE_TOKEN2",
                )

            return DummyIterator([google_cloud_zone])

        def _get_mock_record_sets(page_token=None):
            if not page_token:
                return DummyIterator(
                    [
                        DummyResourceRecordSet(*v)
                        for v in resource_record_sets[:3]
                    ],
                    page_token="MOCK_PAGE_TOKEN",
                )
            elif page_token == "MOCK_PAGE_TOKEN":
                return DummyIterator(
                    [
                        DummyResourceRecordSet(*v)
                        for v in resource_record_sets[3:5]
                    ],
                    page_token="MOCK_PAGE_TOKEN2",
                )
            return DummyIterator(
                [DummyResourceRecordSet(*v) for v in resource_record_sets[5:]]
            )

        google_cloud_zone = DummyGoogleCloudZone('unit.tests.')

        provider = self._get_provider()
        provider.gcloud_client.list_zones = Mock(side_effect=_get_mock_zones)
        google_cloud_zone.list_resource_record_sets = Mock(
            side_effect=_get_mock_record_sets
        )

        self.assertEqual(
            provider.gcloud_zones.get("unit.tests.").dns_name, "unit.tests."
        )

        test_zone = Zone('unit.tests.', [])
        exists = provider.populate(test_zone)
        self.assertTrue(exists)

        # test_zone gets fed the same records as zone does, except it's in
        # the format returned by google API, so after populate they should look
        # exactly the same.
        self.assertEqual(test_zone.records, zone.records)

        test_zone2 = Zone('nonexistent.zone.', [])
        exists = provider.populate(test_zone2, False, False)
        self.assertFalse(exists)

        self.assertEqual(
            len(test_zone2.records),
            0,
            msg="Zone should not get records from wrong domain",
        )

        provider.SUPPORTS = set()
        test_zone3 = Zone('unit.tests.', [])
        provider.populate(test_zone3)
        self.assertEqual(len(test_zone3.records), 0)

    @patch('octodns_googlecloud.dns')
    def test_populate_corner_cases(self, _):
        provider = self._get_provider()
        test_zone = Zone('unit.tests.', [])
        provider._gcloud_zones = {
            "unit.tests.": DummyGoogleCloudZone("unit.tests.", "unit-tests")
        }
        provider._gcloud_zones_records = {
            "unit.tests.": DummyIterator(
                [DummyResourceRecordSet('unit.tests.gr', u'A', 0, [u'1.2.3.4'])]
            )
        }

        provider.populate(test_zone)

        self.assertEqual(len(test_zone.records), 1)

        self.assertEqual(
            test_zone.records.pop().fqdn, u'unit.tests.gr.unit.tests.'
        )

    def test__get_gcloud_zone(self):
        provider = self._get_provider()

        provider.gcloud_client = Mock()
        provider.gcloud_client.list_zones = Mock(return_value=DummyIterator([]))

        self.assertIsNone(
            provider.gcloud_zones.get("nonexistent.zone"),
            msg="Check that nonexistent zones return None when"
            "there's no create=True flag",
        )

        dummy_public_zone = DummyGoogleCloudZone(
            "unit.public.tests", properties={"visibility": "public"}
        )
        dummy_private_zone = DummyGoogleCloudZone(
            "unit.private.tests", properties={"visibility": "private"}
        )
        provider.gcloud_client.list_zones = Mock(
            return_value=DummyIterator([dummy_public_zone, dummy_private_zone])
        )
        # No filtering, should return both public and private zones
        provider._gcloud_zones = None
        provider.private = None
        gcloud_zone = provider.gcloud_zones
        self.assertIsNotNone(gcloud_zone)
        self.assertIn(
            dummy_public_zone,
            gcloud_zone.values(),
            msg="Check public zones are returned when there's no filtering",
        )
        self.assertIn(
            dummy_private_zone,
            gcloud_zone.values(),
            msg="Check private zones are returned when there's no filtering",
        )

        # Filtering for private zones only
        private_provider = self._get_private_provider()
        private_provider.gcloud_client.list_zones = Mock(
            return_value=DummyIterator([dummy_private_zone, dummy_public_zone])
        )
        gcloud_zone = private_provider.gcloud_zones
        self.assertIsNotNone(gcloud_zone)
        self.assertIn(
            dummy_private_zone,
            gcloud_zone.values(),
            msg="Check that only private zones are returned when filtering for private zones",
        )
        self.assertNotIn(
            dummy_public_zone,
            gcloud_zone.values(),
            msg="Check that public zones are not returned when filtering for private zones",
        )

        # Filtering for public zones only
        public_provider = self._get_public_provider()
        public_provider.gcloud_client.list_zones = Mock(
            return_value=DummyIterator([dummy_private_zone, dummy_public_zone])
        )
        gcloud_zone = public_provider.gcloud_zones
        self.assertIsNotNone(gcloud_zone)
        self.assertIn(
            dummy_public_zone,
            gcloud_zone.values(),
            msg="Check that only public zones are returned when filtering for public zones",
        )
        self.assertNotIn(
            dummy_private_zone,
            gcloud_zone.values(),
            msg="Check that private zones are not returned when filtering for public zones",
        )

    def test_gcloud_zones_not_partial(self):
        provider = self._get_provider()
        zones = [
            DummyGoogleCloudZone('first.tests.'),
            DummyGoogleCloudZone('second.tests.'),
        ]
        seen = []

        def pages():
            yield zones[0]
            # nothing is published while the listing is still in progress
            seen.append(provider._gcloud_zones)
            yield zones[1]

        provider.gcloud_client = Mock()
        provider.gcloud_client.list_zones = Mock(
            return_value=DummyIterator(pages())
        )

        self.assertEqual(
            ['first.tests.', 'second.tests.'], list(provider.gcloud_zones)
        )
        self.assertEqual([None], seen)

    def test_gcloud_zones_listed_once(self):
        provider = self._get_provider()
        pages = {
            None: (DummyGoogleCloudZone('first.tests.'), 'page-2'),
            'page-2': (DummyGoogleCloudZone('second.tests.'), None),
        }

        def list_zones(page_token=None):
            # give the other threads time to ask for the zones too
            sleep(0.05)
            zone, next_page_token = pages[page_token]
            return DummyIterator([zone], next_page_token)

        provider.gcloud_client = Mock()
        provider.gcloud_client.list_zones = Mock(side_effect=list_zones)

        n = 4
        barrier = Barrier(n, timeout=10)

        def get_zones(_):
            barrier.wait()
            return list(provider.gcloud_zones)

        with ThreadPoolExecutor(max_workers=n) as executor:
            seen = list(executor.map(get_zones, range(n)))

        self.assertEqual([['first.tests.', 'second.tests.']] * n, seen)
        # once per page, not once per page per thread
        self.assertEqual(2, provider.gcloud_client.list_zones.call_count)

    def test_gcloud_zones_empty_is_cached(self):
        provider = self._get_provider()
        provider.gcloud_client = Mock()
        provider.gcloud_client.list_zones = Mock(return_value=DummyIterator([]))

        self.assertEqual({}, provider.gcloud_zones)
        self.assertEqual({}, provider.gcloud_zones)
        provider.gcloud_client.list_zones.assert_called_once()

        # zones created later on are added to it
        zone = provider._create_gcloud_zone('new.tests.')
        self.assertEqual({zone.dns_name: zone}, provider.gcloud_zones)
        provider.gcloud_client.list_zones.assert_called_once()

    def test_gcloud_zones_failure_not_cached(self):
        provider = self._get_provider()
        zones = [
            DummyGoogleCloudZone('first.tests.'),
            DummyGoogleCloudZone('second.tests.'),
        ]
        provider.gcloud_client = Mock()
        provider.gcloud_client.list_zones = Mock(
            side_effect=[
                DummyIterator(zones[:1], 'page-2'),
                RuntimeError('boom'),
                DummyIterator(zones),
            ]
        )

        with self.assertRaises(RuntimeError):
            provider.gcloud_zones

        # the lock was released and the next access starts over
        self.assertEqual(
            ['first.tests.', 'second.tests.'], list(provider.gcloud_zones)
        )

    def test_gcloud_zone_records_failure_not_cached(self):
        provider = self._get_provider()
        records = [
            DummyResourceRecordSet('a.unit.tests.', 'A', 60, ['1.2.3.4']),
            DummyResourceRecordSet('b.unit.tests.', 'A', 60, ['1.2.3.4']),
        ]
        gcloud_zone = Mock()
        gcloud_zone.dns_name = 'unit.tests.'
        gcloud_zone.list_resource_record_sets = Mock(
            side_effect=[
                # the second page fails
                DummyIterator(records[:1], 'page-2'),
                RuntimeError('boom'),
                # both pages work
                DummyIterator(records[:1], 'page-2'),
                DummyIterator(records[1:]),
            ]
        )

        with self.assertRaises(RuntimeError):
            provider.gcloud_zone_records(gcloud_zone)
        self.assertEqual({}, provider._gcloud_zones_records)

        # the next access starts over and gets everything
        self.assertEqual(records, provider.gcloud_zone_records(gcloud_zone))
        self.assertEqual(
            [None, 'page-2', None, 'page-2'],
            [
                c.kwargs['page_token']
                for c in gcloud_zone.list_resource_record_sets.call_args_list
            ],
        )

    def test__get_rrsets(self):
        provider = self._get_provider()
        dummy_gcloud_zone = DummyGoogleCloudZone("unit.tests")
        for octo_record in octo_records:
            _rrset_func = getattr(provider, f'_rrset_for_{octo_record._type}')
            self.assertEqual(
                _rrset_func(dummy_gcloud_zone, octo_record).record_type,
                octo_record._type,
            )

    def test__create_zone(self):
        provider = self._get_provider()

        provider.gcloud_client = Mock()
        provider.gcloud_client.list_zones = Mock(return_value=DummyIterator([]))

        mock_zone = provider._create_gcloud_zone("nonexistent.zone.mock")

        mock_zone.create.assert_called()
        provider.gcloud_client.zone.assert_called()

    def test__create_zone_ip6_arpa(self):
        def _create_dummy_zone(name, dns_name):
            return DummyGoogleCloudZone(name=name, dns_name=dns_name)

        provider = self._get_provider()

        provider.gcloud_client = Mock()
        provider.gcloud_client.list_zones = Mock(return_value=DummyIterator([]))
        provider.gcloud_client.zone = Mock(side_effect=_create_dummy_zone)

        mock_zone = provider._create_gcloud_zone(
            '0.0.0.0.8.b.d.0.1.0.0.2.ip6.arpa'
        )

        self.assertRegex(mock_zone.name, '^[a-z][a-z0-9-]*[a-z0-9]$')
        self.assertEqual(len(mock_zone.name), 63)

    def test_semicolon_fixup(self):
        provider = self._get_provider()

        self.assertEqual(
            {'values': ['abcd\\; ef\\;g', 'hij\\; klm\\;n']},
            provider._data_for_TXT(
                DummyResourceRecordSet(
                    'unit.tests.', 'TXT', 0, ['abcd; ef;g', 'hij\\; klm\\;n']
                )
            ),
        )


class TestBatchedIterator(TestCase):
    def test_batched_iterator(self):
        self.assertEqual([], list(_batched_iterator([], 10)))
        self.assertEqual([[1]], list(_batched_iterator([1], 10)))
        self.assertEqual([[1, 2]], list(_batched_iterator([1, 2], 10)))

        self.assertEqual([[1, 2, 3]], list(_batched_iterator([1, 2, 3], 4)))
        self.assertEqual([[1, 2, 3]], list(_batched_iterator([1, 2, 3], 3)))
        self.assertEqual([[1, 2], [3]], list(_batched_iterator([1, 2, 3], 2)))
        self.assertEqual([[1], [2], [3]], list(_batched_iterator([1, 2, 3], 1)))

        i = _batched_iterator(range(999), 1000)
        a = next(i)
        self.assertEqual(999, len(a))
        self.assertEqual(range(0, 999), a)
        with self.assertRaises(StopIteration):
            next(i)

        i = _batched_iterator(range(1000), 1000)
        a = next(i)
        self.assertEqual(1000, len(a))
        self.assertEqual(range(0, 1000), a)
        with self.assertRaises(StopIteration):
            next(i)

        i = _batched_iterator(range(1001), 1000)
        a = next(i)
        self.assertEqual(1000, len(a))
        self.assertEqual(range(0, 1000), a)
        b = next(i)
        self.assertEqual(1, len(b))
        self.assertEqual(range(1000, 1001), b)
        with self.assertRaises(StopIteration):
            next(i)

        a, b, c = _batched_iterator(range(2048), 1000)
        self.assertEqual(1000, len(a))
        self.assertEqual(range(0, 1000), a)
        self.assertEqual(1000, len(b))
        self.assertEqual(range(1000, 2000), b)
        self.assertEqual(48, len(c))
        self.assertEqual(range(2000, 2048), c)


class TestGoogleCloudDnssec(TestCase):
    # 64 byte ECDSA P-256 shaped public keys, with the key tags and SHA-256
    # DS digests for unit.tests. computed independently from RFC 4034
    ZSK = 'AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8gISIjJCUmJygpKissLS4vMDEyMzQ1Njc4OTo7PD0+Pw=='
    KSK = 'QEFCQ0RFRkdISUpLTE1OT1BRUlNUVVZXWFlaW1xdXl9gYWJjZGVmZ2hpamtsbW5vcHFyc3R1dnd4eXp7fH1+fw=='
    KSK_DS_DIGEST = (
        'C229401671848CAD33AC10B66B09740873EED819A6F9B5DD165395F0F66342CC'
    )
    PATH = '/projects/mock/managedZones/unit-tests'

    @patch('octodns_googlecloud.dns')
    def _get_provider(self, _, **kwargs):
        kwargs.setdefault('strict_supports', False)
        provider = GoogleCloudProvider(id='mock', project='mock', **kwargs)
        self.connection = provider.gcloud_client._connection
        if not octodns_supports_dnssec:
            # TODO(dnssec): remove this skip once octodns core with DNSSEC support is released
            provider._dnssec_log_ds = Mock()
        return provider

    def _gcloud_zone(self, provider, properties=None, exists=True):
        gcloud_zone = Mock()
        gcloud_zone.dns_name = 'unit.tests.'
        gcloud_zone.name = 'unit-tests'
        gcloud_zone.path = self.PATH
        gcloud_zone._properties = (
            {'visibility': 'public'} if properties is None else properties
        )
        if exists:
            provider._gcloud_zones = {'unit.tests.': gcloud_zone}
        return gcloud_zone

    def _zone(self, enabled=True):
        zone = Zone('unit.tests.', [])
        # set directly, released octoDNS core's Zone doesn't take dnssec
        zone.dnssec = {'enabled': enabled}
        return zone

    def _dns_key(self, **kwargs):
        key = {
            'id': '0',
            'algorithm': 'ecdsap256sha256',
            'publicKey': self.ZSK,
            'isActive': True,
            'type': 'zoneSigning',
            'keyTag': 59408,
        }
        key.update(kwargs)
        return key

    def _ksk(self, **kwargs):
        key = self._dns_key(
            id='1',
            publicKey=self.KSK,
            type='keySigning',
            keyTag=61465,
            digests=[{'type': 'sha256', 'digest': self.KSK_DS_DIGEST}],
        )
        key.update(kwargs)
        return key

    def _plan(self, zone, operations):
        plan = Plan(
            zone,
            zone,
            [],
            True,
            meta={
                'dnssec': {
                    'state': {'signing': False},
                    'enabled': True,
                    'operations': operations,
                }
            },
        )
        if not hasattr(Plan, 'dnssec_meta'):
            # TODO(dnssec): remove this once octodns core with DNSSEC support
            # is released, it stands in for Plan.dnssec_meta
            plan.dnssec_meta = {'dnssec': plan.meta['dnssec']}
        return plan

    def test_supports(self):
        provider = self._get_provider()
        self.assertTrue(provider.SUPPORTS_DNSSEC)
        # released core doesn't have it
        self.assertFalse(
            getattr(provider, 'SUPPORTS_DNSSEC_DS_WITHDRAWAL', False)
        )

    def test_gcloud_private_attributes(self):
        # DNSSEC relies on private attributes of google-cloud-dns, which has
        # no public DNSSEC API. This fails if a release removes them.
        client = gcloud_dns.Client(
            project='mock', credentials=AnonymousCredentials()
        )
        gcloud_zone = client.zone('unit-tests', 'unit.tests.')
        self.assertIsInstance(
            gcloud_zone._properties,
            dict,
            'google-cloud-dns ManagedZone._properties is missing or not a dict',
        )
        self.assertTrue(
            callable(getattr(client._connection, 'api_request', None)),
            'google-cloud-dns Client._connection.api_request is missing or '
            'not callable',
        )

    def test_gcloud_helpers(self):
        provider = self._get_provider()
        gcloud_zone = Mock()
        gcloud_zone._properties = {'a': 'b'}
        self.assertIs(
            gcloud_zone._properties,
            provider._gcloud_zone_properties(gcloud_zone),
        )
        self.connection.api_request.return_value = {'x': 1}
        self.assertEqual(
            {'x': 1}, provider._gcloud_api_request(method='GET', path='/p')
        )
        self.connection.api_request.assert_called_once_with(
            method='GET', path='/p'
        )

    def test_dnssec_zone_operation_pending(self):
        provider = self._get_provider()
        gcloud_zone = self._gcloud_zone(provider)
        ops = f'{self.PATH}/operations'

        # no operations key
        self.connection.api_request.return_value = {}
        self.assertFalse(provider._gcloud_zone_operation_pending(gcloud_zone))
        self.connection.api_request.assert_called_once_with(
            method='GET', path=ops, query_params={}
        )

        # all done
        self.connection.reset_mock()
        self.connection.api_request.return_value = {
            'operations': [{'status': 'done'}, {'status': 'done'}]
        }
        self.assertFalse(provider._gcloud_zone_operation_pending(gcloud_zone))

        # pending on a later page, every page is read
        self.connection.reset_mock()
        self.connection.api_request.side_effect = [
            {'operations': [{'status': 'done'}], 'nextPageToken': 'next'},
            {'operations': [{'status': 'done'}, {'status': 'pending'}]},
        ]
        self.assertTrue(provider._gcloud_zone_operation_pending(gcloud_zone))
        self.assertEqual(
            [{}, {'pageToken': 'next'}],
            [
                c.kwargs['query_params']
                for c in self.connection.api_request.call_args_list
            ],
        )

        # pending on the first page stops reading
        self.connection.reset_mock()
        self.connection.api_request.side_effect = [
            {'operations': [{'status': 'pending'}], 'nextPageToken': 'next'}
        ]
        self.assertTrue(provider._gcloud_zone_operation_pending(gcloud_zone))
        self.assertEqual(1, self.connection.api_request.call_count)

    def test_dnssec_state(self):
        provider = self._get_provider()
        zone = self._zone()
        self.connection.api_request.return_value = {}

        # zone doesn't exist yet
        provider._gcloud_zones = {'other.tests.': Mock()}
        self.assertEqual({'signing': False}, provider._dnssec_state(zone))

        # no dnssecConfig is off
        gcloud_zone = self._gcloud_zone(provider)
        self.assertEqual(
            {'signing': False, 'provider_state': 'off'},
            provider._dnssec_state(zone),
        )

        for state, signing in (
            ('off', False),
            ('on', True),
            ('transfer', True),
        ):
            gcloud_zone._properties = {'dnssecConfig': {'state': state}}
            self.assertEqual(
                {'signing': signing, 'provider_state': state},
                provider._dnssec_state(zone),
            )

        # dnssecConfig without a state is off
        gcloud_zone._properties = {'dnssecConfig': {'nonExistence': 'nsec3'}}
        self.assertEqual(
            {'signing': False, 'provider_state': 'off'},
            provider._dnssec_state(zone),
        )

        # private zones can't be signed
        gcloud_zone._properties = {
            'visibility': 'private',
            'dnssecConfig': {'state': 'on'},
        }
        self.assertEqual(
            {'signing': False, 'provider_state': 'private'},
            provider._dnssec_state(zone),
        )

        # unknown state, nothing should be planned on top of it
        gcloud_zone._properties = {'dnssecConfig': {'state': 'bogus'}}
        with self.assertLogs(provider.log, 'WARNING') as logs:
            self.assertEqual(
                {
                    'signing': None,
                    'in_progress': True,
                    'provider_state': 'bogus',
                },
                provider._dnssec_state(zone),
            )
        self.assertTrue(any('unrecognized' in m for m in logs.output))

        # a pending operation is in progress, whatever the state says
        gcloud_zone._properties = {'dnssecConfig': {'state': 'on'}}
        self.connection.api_request.return_value = {
            'operations': [{'status': 'pending'}]
        }
        self.assertEqual(
            {'signing': True, 'in_progress': True, 'provider_state': 'on'},
            provider._dnssec_state(zone),
        )
        gcloud_zone._properties = {}
        self.assertEqual(
            {'signing': False, 'in_progress': True, 'provider_state': 'off'},
            provider._dnssec_state(zone),
        )

        # operations are only listed for existing public zones with a
        # recognized state
        self.connection.reset_mock()
        gcloud_zone._properties = {'visibility': 'private'}
        provider._dnssec_state(zone)
        gcloud_zone._properties = {'dnssecConfig': {'state': 'bogus'}}
        with self.assertLogs(provider.log, 'WARNING'):
            provider._dnssec_state(zone)
        provider._gcloud_zones = {'other.tests.': Mock()}
        provider._dnssec_state(zone)
        self.connection.api_request.assert_not_called()

    def test_dnssec_keys_none(self):
        provider = self._get_provider()
        zone = self._zone()
        # an empty response, so a stray call fails the assertions below
        # rather than paging forever through MagicMocks
        self.connection.api_request.return_value = {}

        # missing zone
        provider._gcloud_zones = {'other.tests.': Mock()}
        self.assertEqual([], provider._dnssec_keys(zone))
        self.connection.api_request.assert_not_called()

        # private zone
        self._gcloud_zone(provider, {'visibility': 'private'})
        self.assertEqual([], provider._dnssec_keys(zone))
        self.connection.api_request.assert_not_called()

        # off, in any of its forms, doesn't list keys
        for properties in (
            {},
            {'dnssecConfig': {}},
            {'dnssecConfig': {'state': 'off'}},
        ):
            self._gcloud_zone(provider, properties)
            self.assertEqual([], provider._dnssec_keys(zone))
            self.connection.api_request.assert_not_called()

        # no keys
        self._gcloud_zone(provider, {'dnssecConfig': {'state': 'on'}})
        self.connection.api_request.return_value = {'kind': 'dns#dnsKeysList'}
        self.assertEqual([], provider._dnssec_keys(zone))
        self.connection.api_request.assert_called_once_with(
            method='GET',
            path=f'{self.PATH}/dnsKeys',
            query_params={'digestType': 'sha256'},
        )

        # transfer and unrecognized states still list keys
        for state in ('transfer', 'bogus'):
            self.connection.reset_mock()
            self._gcloud_zone(provider, {'dnssecConfig': {'state': state}})
            self.assertEqual([], provider._dnssec_keys(zone))
            self.assertEqual(1, self.connection.api_request.call_count)

    def test_dnssec_keys(self):
        provider = self._get_provider()
        zone = self._zone()
        self._gcloud_zone(provider, {'dnssecConfig': {'state': 'on'}})
        self.connection.api_request.side_effect = [
            {
                'dnsKeys': [
                    self._ksk(),
                    # still being generated
                    self._dns_key(id='2', publicKey=None),
                    # unknown algorithm
                    self._dns_key(id='3', algorithm='bogus'),
                ],
                'nextPageToken': 'next',
            },
            {
                'dnsKeys': [
                    self._dns_key(),
                    # inactive, no digests
                    self._dns_key(id='4', isActive=False, digests=[]),
                    # unknown and empty digests are ignored
                    self._ksk(
                        id='5',
                        isActive=False,
                        digests=[
                            {'type': 'bogus', 'digest': 'abc'},
                            {'type': 'sha384', 'digest': ''},
                        ],
                    ),
                    self._ksk(
                        id='6',
                        algorithm='rsasha256',
                        digests=[
                            {'type': 'sha1', 'digest': 'abc'},
                            {'type': 'sha384', 'digest': 'def'},
                        ],
                    ),
                ]
            },
        ]
        with self.assertLogs(provider.log, 'WARNING') as logs:
            keys = provider._dnssec_keys(zone)
        self.assertTrue(any('bogus' in m for m in logs.output))
        self.assertEqual(
            [
                {
                    'dnskey': {
                        'flags': 257,
                        'protocol': 3,
                        'algorithm': 13,
                        'public_key': self.KSK,
                    },
                    'role': 'ksk',
                    'state': 'active',
                    'ds': [
                        {
                            'key_tag': 61465,
                            'algorithm': 13,
                            'digest_type': 2,
                            'digest': self.KSK_DS_DIGEST,
                        }
                    ],
                },
                {
                    'dnskey': {
                        'flags': 256,
                        'protocol': 3,
                        'algorithm': 13,
                        'public_key': self.ZSK,
                    },
                    'role': 'zsk',
                    'state': 'active',
                },
                {
                    'dnskey': {
                        'flags': 256,
                        'protocol': 3,
                        'algorithm': 13,
                        'public_key': self.ZSK,
                    },
                    'role': 'zsk',
                    'state': 'retired',
                },
                {
                    'dnskey': {
                        'flags': 257,
                        'protocol': 3,
                        'algorithm': 13,
                        'public_key': self.KSK,
                    },
                    'role': 'ksk',
                    'state': 'retired',
                },
                {
                    'dnskey': {
                        'flags': 257,
                        'protocol': 3,
                        'algorithm': 8,
                        'public_key': self.KSK,
                    },
                    'role': 'ksk',
                    'state': 'active',
                    'ds': [
                        {
                            'key_tag': 61465,
                            'algorithm': 8,
                            'digest_type': 1,
                            'digest': 'abc',
                        },
                        {
                            'key_tag': 61465,
                            'algorithm': 8,
                            'digest_type': 4,
                            'digest': 'def',
                        },
                    ],
                },
            ],
            keys,
        )
        self.assertEqual(
            [
                {'digestType': 'sha256'},
                {'digestType': 'sha256', 'pageToken': 'next'},
            ],
            [
                c.kwargs['query_params']
                for c in self.connection.api_request.call_args_list
            ],
        )

    # TODO(dnssec): remove this skip once octodns core with DNSSEC support is released
    @skipIf(not octodns_supports_dnssec, 'octoDNS without DNSSEC support')
    def test_dnssec_keys_core(self):
        provider = self._get_provider()
        zone = self._zone()
        self._gcloud_zone(provider, {'dnssecConfig': {'state': 'on'}})
        self.connection.api_request.return_value = {
            'dnsKeys': [self._dns_key(), self._ksk()]
        }
        keys = provider.dnssec_keys(zone)
        self.assertEqual(['ksk', 'zsk'], [k['role'] for k in keys])
        self.assertEqual([61465, 59408], [k['key_tag'] for k in keys])
        # core cross-checked Google's DS against the DNSKEY
        self.assertEqual(self.KSK_DS_DIGEST, keys[0]['ds'][0]['digest'].upper())
        self.assertEqual([], keys[1]['ds'])

        # a DS that doesn't match its key is rejected
        self.connection.api_request.return_value = {
            'dnsKeys': [
                self._ksk(digests=[{'type': 'sha256', 'digest': 'AB' * 32}])
            ]
        }
        with self.assertRaises(ProviderException) as ctx:
            provider.dnssec_keys(zone)
        self.assertIn("doesn't match", str(ctx.exception))

    def test_dnssec_set_state(self):
        provider = self._get_provider()
        zone = self._zone()
        gcloud_zone = self._gcloud_zone(provider)

        # done right away
        self.connection.api_request.return_value = {'id': '7', 'status': 'done'}
        provider._dnssec_set_state(gcloud_zone, zone, 'on')
        self.connection.api_request.assert_called_once_with(
            method='PATCH',
            path=self.PATH,
            data={'dnssecConfig': {'state': 'on'}},
        )
        gcloud_zone.reload.assert_called_once_with()

        # pending, then done
        self.connection.reset_mock()
        gcloud_zone.reload.reset_mock()
        self.connection.api_request.side_effect = [
            {'id': '7', 'status': 'pending'},
            {'id': '7', 'status': 'pending'},
            {'id': '7', 'status': 'done'},
        ]
        with patch('octodns_googlecloud.time.sleep') as sleep:
            provider._dnssec_set_state(gcloud_zone, zone, 'off')
        self.assertEqual(2, sleep.call_count)
        self.assertEqual(
            [
                ('PATCH', self.PATH),
                ('GET', f'{self.PATH}/operations/7'),
                ('GET', f'{self.PATH}/operations/7'),
            ],
            [
                (c.kwargs['method'], c.kwargs['path'])
                for c in self.connection.api_request.call_args_list
            ],
        )
        gcloud_zone.reload.assert_called_once_with()

        # never finishes, warns and moves on
        self.connection.reset_mock()
        gcloud_zone.reload.reset_mock()
        self.connection.api_request.side_effect = None
        self.connection.api_request.return_value = {
            'id': '7',
            'status': 'pending',
        }
        with patch('octodns_googlecloud.time.sleep') as sleep:
            with self.assertLogs(provider.log, 'WARNING') as logs:
                provider._dnssec_set_state(gcloud_zone, zone, 'on')
        self.assertEqual(120, sleep.call_count)
        self.assertEqual(121, self.connection.api_request.call_count)
        self.assertTrue(any('still waiting' in m for m in logs.output))
        gcloud_zone.reload.assert_called_once_with()

    def test_dnssec_enable_stop_signing(self):
        provider = self._get_provider()
        zone = self._zone()
        gcloud_zone = self._gcloud_zone(provider)
        provider._dnssec_set_state = Mock()
        provider._dnssec_log_ds = Mock()

        provider._dnssec_enable(gcloud_zone, zone)
        provider._dnssec_set_state.assert_called_once_with(
            gcloud_zone, zone, 'on'
        )
        provider._dnssec_log_ds.assert_called_once_with(zone)

        provider._dnssec_set_state.reset_mock()
        provider._dnssec_log_ds.reset_mock()
        provider._dnssec_stop_signing(gcloud_zone, zone)
        provider._dnssec_set_state.assert_called_once_with(
            gcloud_zone, zone, 'off'
        )
        provider._dnssec_log_ds.assert_not_called()

    def test_apply_dnssec(self):
        provider = self._get_provider()
        zone = self._zone()
        gcloud_zone = self._gcloud_zone(provider)
        gcloud_zone.changes.return_value.status = 'done'
        provider._dnssec_enable = Mock()
        provider._dnssec_stop_signing = Mock()

        # no meta
        provider._apply(Plan(zone, zone, [], True))
        provider._dnssec_enable.assert_not_called()

        # meta without dnssec
        provider._apply(Plan(zone, zone, [], True, meta={}))
        provider._dnssec_enable.assert_not_called()

        provider._apply(self._plan(zone, ['enable']))
        provider._dnssec_enable.assert_called_once_with(gcloud_zone, zone)
        provider._dnssec_stop_signing.assert_not_called()

        provider._dnssec_enable.reset_mock()
        provider._apply(self._plan(zone, ['stop_signing']))
        provider._dnssec_enable.assert_not_called()
        provider._dnssec_stop_signing.assert_called_once_with(gcloud_zone, zone)

        with self.assertRaises(RuntimeError) as ctx:
            provider._apply(self._plan(zone, ['withdraw_ds']))
        self.assertEqual(
            'unit.tests.: unsupported DNSSEC operation withdraw_ds',
            str(ctx.exception),
        )

    # TODO(dnssec): remove this skip once octodns core with DNSSEC support is released
    @skipIf(not octodns_supports_dnssec, 'octoDNS without DNSSEC support')
    def test_apply_dnssec_meta_needs_dnssec_config(self):
        provider = self._get_provider()
        gcloud_zone = self._gcloud_zone(provider)
        gcloud_zone.changes.return_value.status = 'done'
        provider._dnssec_enable = Mock()
        meta = {
            'dnssec': {
                'state': {'signing': False},
                'enabled': True,
                'operations': ['enable'],
            }
        }

        # operations in meta, but the desired zone doesn't configure dnssec,
        # so they aren't core's and nothing runs
        zone = Zone('unit.tests.', [])
        plan = Plan(zone, zone, [], True, meta=meta)
        self.assertIsNone(plan.dnssec_meta)
        provider._apply(plan)
        provider._dnssec_enable.assert_not_called()

        # with dnssec configured they run
        zone = self._zone()
        plan = Plan(zone, zone, [], True, meta=meta)
        provider._apply(plan)
        provider._dnssec_enable.assert_called_once_with(gcloud_zone, zone)

    def test_apply_dnssec_new_zone(self):
        provider = self._get_provider()
        zone = self._zone()
        provider._gcloud_zones = {'other.tests.': Mock()}
        created = self._gcloud_zone(provider, exists=False)
        created.changes.return_value.status = 'done'
        provider._create_gcloud_zone = Mock(return_value=created)
        provider._dnssec_enable = Mock()

        provider._apply(self._plan(zone, ['enable']))
        provider._create_gcloud_zone.assert_called_once_with('unit.tests.')
        provider._dnssec_enable.assert_called_once_with(created, zone)

    def test_apply_dnssec_end_to_end(self):
        provider = self._get_provider()
        zone = self._zone()
        gcloud_zone = self._gcloud_zone(provider)
        gcloud_zone.changes.return_value.status = 'done'
        self.connection.api_request.return_value = {'id': '7', 'status': 'done'}
        provider._dnssec_log_ds = Mock()

        provider._apply(self._plan(zone, ['enable']))
        self.connection.api_request.assert_called_once_with(
            method='PATCH',
            path=self.PATH,
            data={'dnssecConfig': {'state': 'on'}},
        )
        gcloud_zone.reload.assert_called_once_with()
        provider._dnssec_log_ds.assert_called_once_with(zone)

    # TODO(dnssec): remove this skip once octodns core with DNSSEC support is released
    @skipIf(not octodns_supports_dnssec, 'octoDNS without DNSSEC support')
    def test_apply_dnssec_enable_logs_ds(self):
        provider = self._get_provider()
        zone = self._zone()
        gcloud_zone = self._gcloud_zone(provider)
        gcloud_zone.changes.return_value.status = 'done'

        def reload():
            gcloud_zone._properties = {'dnssecConfig': {'state': 'on'}}

        gcloud_zone.reload.side_effect = reload

        def api_request(method, path, query_params=None, data=None):
            if method == 'PATCH':
                return {'id': '7', 'status': 'done'}
            if path.endswith('/operations'):
                return {'operations': operations}
            return {'dnsKeys': [self._dns_key(), self._ksk()]}

        self.connection.api_request.side_effect = api_request

        # done, core's real _dnssec_log_ds logs the KSK's DS
        operations = [{'id': '7', 'status': 'done'}]
        with self.assertLogs(provider.log, 'INFO') as logs:
            provider._apply(self._plan(zone, ['enable']))
        ds = [m for m in logs.output if 'DS for unit.tests.' in m]
        self.assertEqual(1, len(ds))
        self.assertIn(f'61465 13 2 {self.KSK_DS_DIGEST.lower()}', ds[0])

        # still pending at Google, the DS isn't ready yet
        gcloud_zone._properties = {}
        operations = [{'id': '7', 'status': 'pending'}]
        with self.assertLogs(provider.log, 'INFO') as logs:
            provider._apply(self._plan(zone, ['enable']))
        self.assertTrue(
            any('not ready to publish' in m for m in logs.output), logs.output
        )
        self.assertFalse(any('DS for unit.tests.' in m for m in logs.output))

    def test_process_desired_zone_private(self):
        zone = self._zone()

        # strict
        provider = self._get_provider(strict_supports=True)
        self._gcloud_zone(provider, {'visibility': 'private'})
        with self.assertRaises(SupportsException) as ctx:
            provider._process_desired_zone(zone)
        self.assertIn(
            'DNSSEC not supported for private zone unit.tests.',
            str(ctx.exception),
        )

        # not strict, the dnssec config is dropped
        provider = self._get_provider()
        self._gcloud_zone(provider, {'visibility': 'private'})
        with self.assertLogs(provider.log, 'WARNING') as logs:
            desired = provider._process_desired_zone(zone)
        self.assertEqual({}, desired.dnssec)
        self.assertTrue(any('ignoring dnssec config' in m for m in logs.output))

    def test_process_desired_zone_untouched(self):
        provider = self._get_provider()

        # public zone
        zone = self._zone()
        self._gcloud_zone(provider)
        self.assertEqual(
            {'enabled': True}, provider._process_desired_zone(zone).dnssec
        )

        # zone doesn't exist yet
        provider._gcloud_zones = {'other.tests.': Mock()}
        self.assertEqual(
            {'enabled': True}, provider._process_desired_zone(zone).dnssec
        )

        # disabled, private or not
        zone = self._zone(enabled=False)
        self._gcloud_zone(provider, {'visibility': 'private'})
        self.assertEqual(
            {'enabled': False}, provider._process_desired_zone(zone).dnssec
        )

        # no dnssec at all, e.g. released octoDNS core
        zone = Zone('unit.tests.', [])
        if hasattr(zone, 'dnssec'):
            zone.dnssec = {}
        desired = provider._process_desired_zone(zone)
        self.assertIs(zone, desired)
        self.assertEqual({}, getattr(desired, 'dnssec', {}))

    # TODO(dnssec): remove this skip once octodns core with DNSSEC support is released
    @skipIf(not octodns_supports_dnssec, 'octoDNS without DNSSEC support')
    def test_plan(self):
        provider = self._get_provider()
        gcloud_zone = self._gcloud_zone(provider)
        provider.populate = Mock(return_value=True)
        # no operations, no keys
        self.connection.api_request.return_value = {}

        enable = Zone('unit.tests.', [], dnssec={'enabled': True})
        disable = Zone('unit.tests.', [], dnssec={'enabled': False})

        # off
        plan = provider.plan(enable)
        self.assertEqual(['enable'], plan.meta['dnssec']['operations'])
        self.assertEqual(
            {'signing': False, 'provider_state': 'off'},
            {
                k: v
                for k, v in plan.meta['dnssec']['state'].items()
                if k in ('signing', 'provider_state')
            },
        )
        self.assertIsNone(provider.plan(disable))

        # on and transfer
        for state in ('on', 'transfer'):
            gcloud_zone._properties = {'dnssecConfig': {'state': state}}
            self.assertIsNone(provider.plan(enable))
            plan = provider.plan(disable)
            self.assertEqual(
                ['stop_signing'], plan.meta['dnssec']['operations']
            )

        # private zones are never signed
        gcloud_zone._properties = {'visibility': 'private'}
        self.assertIsNone(provider.plan(enable))

        # a pending operation holds DNSSEC planning
        gcloud_zone._properties = {'dnssecConfig': {'state': 'off'}}
        self.connection.api_request.return_value = {
            'operations': [{'status': 'pending'}]
        }
        self.assertIsNone(provider.plan(enable))
        gcloud_zone._properties = {'dnssecConfig': {'state': 'on'}}
        self.assertIsNone(provider.plan(disable))

    # TODO(dnssec): remove this skip once octodns core with DNSSEC support is released
    @skipIf(not octodns_supports_dnssec, 'octoDNS without DNSSEC support')
    def test_apply_core_plan(self):
        from octodns.provider.base import DnssecOperation

        provider = self._get_provider()
        gcloud_zone = self._gcloud_zone(provider)
        gcloud_zone.changes.return_value.status = 'done'
        provider.populate = Mock(return_value=True)
        provider._dnssec_enable = Mock()
        provider._dnssec_stop_signing = Mock()
        # no operations
        self.connection.api_request.return_value = {}

        # core plans DnssecOperation members, which _apply runs
        plan = provider.plan(Zone('unit.tests.', [], dnssec={'enabled': True}))
        self.assertEqual(
            [DnssecOperation.ENABLE], plan.meta['dnssec']['operations']
        )
        self.assertEqual({'dnssec': plan.meta['dnssec']}, plan.dnssec_meta)
        provider._apply(plan)
        provider._dnssec_enable.assert_called_once_with(
            gcloud_zone, plan.desired
        )

        gcloud_zone._properties = {'dnssecConfig': {'state': 'on'}}
        plan = provider.plan(Zone('unit.tests.', [], dnssec={'enabled': False}))
        self.assertEqual(
            [DnssecOperation.STOP_SIGNING], plan.meta['dnssec']['operations']
        )
        provider._apply(plan)
        provider._dnssec_stop_signing.assert_called_once_with(
            gcloud_zone, plan.desired
        )
