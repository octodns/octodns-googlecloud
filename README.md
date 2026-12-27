## Google Cloud DNS provider for octoDNS

An [octoDNS](https://github.com/octodns/octodns/) provider that targets [Google Cloud DNS](https://cloud.google.com/dns).

### Installation

#### Command line

```
pip install octodns-googlecloud
```

#### requirements.txt/setup.py

Pinning specific versions or SHAs is recommended to avoid unplanned upgrades.

##### Versions

```
# Start with the latest versions and don't just copy what's here
octodns==0.9.14
octodns-googlecloud==0.0.1
```

##### SHAs

```
# Start with the latest/specific versions and don't just copy what's here
-e git+https://git@github.com/octodns/octodns.git@9da19749e28f68407a1c246dfdf65663cdc1c422#egg=octodns
-e git+https://git@github.com/octodns/octodns-googlecloud.git@ec9661f8b335241ae4746eea467a8509205e6a30#egg=octodns_googlecloud
```

### Configuration

```yaml
providers:
  googlecloud:
    class: octodns_googlecloud.GoogleCloudProvider
    # Credentials file for a service_account or other account can be
    # specified with the GOOGLE_APPLICATION_CREDENTIALS environment
    # variable. (https://console.cloud.google.com/apis/credentials)
    #
    # The project to work on (not required)
    # project: foobar
    #
    # The File with the google credentials (not required). If used, the
    # "project" parameter needs to be set, else it will fall back to the
    #  "default credentials"
    # credentials_file: ~/google_cloud_credentials_file.json
    #
    # GoogleCloudProvider submits changes in batches. The default batch size
    # is 1000, which is also roughly the maximum size that google supports.
    # If your plan & apply makes more than batch_size changes they will be
    # broken up into smaller sets of at most that size.
    # batch_size: 1000
    #
    # Optionally restrict hosted zone lookup to only private or public zones.
    # Set to true to only use private zones, false for public zones, or omit for no restriction.
    # If set to true, zone creation is disabled, cause gcp python dns api doesn't allow to create private zone
    #private: False
```

### Support Information

#### Records

GoogleCloudProvider supports A, AAAA, CAA, CNAME, MX, NAPTR, NS, PTR, SPF, SRV, and TXT

#### Root NS records

GoogleCloudProvider support full root NS record management

#### DNSSEC

GoogleCloudProvider supports the zone-level `dnssec.enabled` setting. It requires an octoDNS release with DNSSEC support. With earlier octoDNS releases the provider works as before, without DNSSEC.

- A zone whose Google Cloud DNS DNSSEC state is `on` or `transfer` is considered signed. `off`, or no DNSSEC config, is unsigned. octoDNS enables signing by setting the state to `on` and disables it by setting it to `off`. octoDNS doesn't switch between `transfer` and `on`: `enabled: true` leaves a zone in `transfer` state as it is, and `enabled: false` sets it to `off` the same as a zone in `on` state.
- The zone's signing keys are reported as KSKs or ZSKs, with the DS records Google Cloud DNS provides. Active keys are `active` and inactive keys are `retired`. A `retired` key may also be one Google has pre-published but isn't signing with yet, because the API only says whether a key is active. Once the zone is signing, `octodns-dnssec --output-format records` shows the DS records to publish at the parent. While Google is still enabling DNSSEC it reports that they aren't ready yet.
- Private zones don't support DNSSEC. `dnssec.enabled: true` on one is ignored, or an error with `strict_supports`.
- The key algorithm and NSEC/NSEC3 are left at Google Cloud DNS's defaults, RSASHA256 with a 2048-bit KSK and a 1024-bit ZSK, and NSEC3.
- While any operation on the zone is pending at Google, octoDNS plans no DNSSEC change and reports it as in progress.
- Changing DNSSEC needs the `dns.managedZones.update`, `dns.managedZones.get` and `dns.managedZoneOperations.get` permissions, reading pending operations while planning needs `dns.managedZoneOperations.list`, and reporting keys needs `dns.dnsKeys.list`. `roles/dns.admin` has all of these.
- octoDNS can't change the parent's DS records. Remove the DS at the parent before disabling DNSSEC, otherwise validating resolvers will fail to resolve the zone.

#### Dynamic

GoogleCloudProvider does not support dynamic records.

### Development

See the [/script/](/script/) directory for some tools to help with the development process. They generally follow the [Script to rule them all](https://github.com/github/scripts-to-rule-them-all) pattern. Most useful is `./script/bootstrap` which will create a venv and install both the runtime and development related requirements. It will also hook up a pre-commit hook that covers most of what's run by CI.
