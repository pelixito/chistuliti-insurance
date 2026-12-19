"""Offline selection of pinned public forms for the reference index only."""

import csv
import hashlib
import io
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from zipfile import ZipFile

from pypdf import PdfReader


@dataclass(frozen=True)
class ReferenceSource:
    key: str
    product: str
    url: str
    kind: str
    pages: str
    data: bytes
    text_pages: list[str]


def _read_pages(data: bytes) -> list[str]:
    return [page.extract_text() for page in PdfReader(io.BytesIO(data)).pages]


def iter_sources(root: Path) -> Iterator[ReferenceSource]:
    """Read only approved local PDF/metadata pairs, retaining page offsets."""
    seen = set()
    for name in ("dms-public", "kasko-51", "osago-public"):
        path = root / (name + ".zip")
        if not path.is_file():
            continue
        product = name.split("-")[0]
        with ZipFile(path) as archive:
            members = set(archive.namelist())
            csv_name = name + ".csv"
            if csv_name not in members or archive.getinfo(csv_name).file_size > 2_000_000:
                continue
            rows = csv.reader(io.StringIO(archive.read(csv_name).decode("utf-8-sig")))
            next(rows, None)
            for row in rows:
                if len(row) != (4 if product == "kasko" else 6):
                    continue
                key = Path(row[-1]).stem.lower()
                if not key.startswith(product + "-") or key not in _APPROVED:
                    continue
                if row[-1] not in members:
                    continue
                info = archive.getinfo(row[-1])
                if info.file_size > 32 * 1024 * 1024:
                    continue
                data = archive.read(info)
                if hashlib.sha256(json.dumps(row).encode() + data).hexdigest() != _APPROVED[key]:
                    continue
                texts = _read_pages(data)
                normalized = " ".join(" ".join(texts).casefold().split())
                fingerprint = hashlib.sha256(normalized.encode()).digest()
                if (fingerprint in seen or len(re.findall("[а-яё]", normalized)) < 350
                        or not all(page.strip() for page in texts)):
                    continue
                if product == "kasko":
                    url = row[2].split("#")[0]
                    pages = f"1–{len(texts)}"
                else:
                    url, pages = row[3:5]
                    nums = [int(n) for n in re.findall(r"\d+", pages)]
                    if not nums or nums[-1] - nums[0] + 1 != len(texts):
                        continue
                seen.add(fingerprint)
                yield ReferenceSource(key, product, url, row[1], pages, data, texts)


_APPROVED = {
    "dms-001": "4cfe137e992ca7b7623f49afd458c9d7b6749691ce542966687e15725dc8f84d",
    "dms-002": "6c1ba4a8bc4e0e2a727c9e31e3ff4cd924bf68a2d2960a0713976fd6881bb1aa",
    "dms-003": "47c61543a536cc3d4ecad590de942175ef0ce7020e1ab6f08e72a130c3abebbf",
    "dms-004": "9812b34f8dede6e1289ae218e20f3805c28b2f6f21194e307ce592301746740b",
    "dms-005": "e5a5a408807a319230d60ee659cad25db8fca69c85e902adc02946c68110821d",
    "dms-006": "2c6bcda0bc5977f6c0f68ef8a8ab90680e90742811ac7b752ad14e4d429caf0e",
    "dms-007": "2807de705320225fa5ab822a1dd86f63c009de55311c0125d3083132f5e7078e",
    "dms-008": "90aa26a4838df63ee8b69a5c4efa06c284af8ede60c78fe34ffb8d0331c0d32b",
    "dms-009": "eea202b0d21890dbb2cae30d6ecdd84a9ed55d973d183f21e11277100be4ad18",
    "dms-010": "d50ad8eded8ad29051337a00166ee44e7a758ee29b9d201ee26cb946952c3a8d",
    "dms-011": "6fe348558cbe7e53b527dcd710d16ac330f6baf077d11ccd66380e6cbfe7d920",
    "dms-018": "ebdce8f3edec3ad5488ca4a9959a40884d40beedcda9ddc2428b491b291cc653",
    "dms-019": "c4fac156be93c923f8a4861f52dc011173b58580e558e203f157cc995be2735e",
    "dms-020": "893296553247235363c8ad852e4efc43ddebeebe8e0824efe435bb499df19bb2",
    "dms-021": "85d3228b3149658fc387c39ef7782ff6680f0266e346a6e7c2b9f324e09db640",
    "dms-022": "d730888e246383c7e513b73db3d630572dc5ad0f0a98f2db142fdacad315d303",
    "dms-024": "1a88d5d459a929b4ba284210ff8fab872a7be725517f59b59a1897e76b8149fc",
    "dms-025": "616caedf49c9b902471408c1ae180280c2d4885bccb529e467e2c7ccd3dc187c",
    "dms-026": "590d58f4ac73a22079dae8dc3d34efd0126a875b821ae3534c1d63a60b919c06",
    "dms-027": "d2f29a3c8741f651d224f4880ccfa397c271f34e30cc352636e83c7cea5eacea",
    "dms-028": "ded830e3595d7ad4c9210bb33e8951a67824eb39854850eea353829075a5ad15",
    "dms-029": "357449ff52b8c033ce3d445b215c6e999cf60dc0fd0fbdf5dc10c26087584abe",
    "dms-031": "446df0334ef5ad81e179847cd9f7c4bcdb188d9ecc4c6be07e74bf2cf46e5fa7",
    "dms-032": "63420f3a3f7c8aa19c5344e11cf1001b9d0bf96879b7ddd14f86978e1ed6cca8",
    "dms-033": "d0eeb229adef9960b548286230089d888b7f14be3ce7d18d5adf6129272a30cc",
    "dms-036": "c7f4f40ac36bb9c63eaa4a6e7ab1abf8263f61cb490185f3325d6f04e752a619",
    "dms-038": "179f747f2f2e0000296fe6e8c5a020f7a1611a9b8a8a5a745a3851b808792896",
    "dms-039": "83cd8cacba162890fc195c00ff6bfca7dec7f8688848554d04648df79622337f",
    "dms-040": "d2a0ac7b011e2232334cbad55ac5622ca041bc318de69835300fc12c7ea7456d",
    "dms-045": "39e0445d8050f829f951569466cfc455e3948c09eb321b0d1eb139ab29aa322b",
    "dms-046": "328f34ea60318f66c7c9739a912434c86a9cfbd2ace61fcabf046cf0449a05b6",
    "dms-047": "aeb457866e967cf5c976aab61afe2d053f759d5b06b4505d04ae0ba48cf368ec",
    "dms-048": "61d66b94186df25cbeede787799af0a1cb7e3aaad91840814ed2a69cb2723125",
    "dms-049": "ed9fe272213ae5438ed46fd325a7dc724d0967179bb5cd9a826217064215134b",
    "dms-050": "b82504f01da383b640bc183da02a6326eba4327d34c524799ae7672c3a5ed3d9",
    "dms-051": "815d1f06a2e0948670774491efe782847ff79faab8f5495ea57f941dac681aff",
    "dms-052": "6cfb2256017dd9bb6ddc5f58b56a7936281f56ee0f9d531292e1fc42fd7d0126",
    "dms-053": "708daaa2e6aa9f299aead0032dc19f0016b37a09d441a17fc5e1c084a035462b",
    "dms-055": "e645809991340bff7f21497d352de2834614bffc52093c92dbd80deb5f208600",
    "dms-056": "72996e5aedfeee50fb888ff436f2bbca2f601aa082e5ca519797581132cfe95e",
    "dms-057": "c947be6462845b95d27925d6c177f7ab8043bc2b6a1a11e1ca3d72fec6b5af86",
    "dms-058": "f22530a4e106762ab83dec999f50514d34d1052faa149bd6e4b9bfd610a7d06e",
    "dms-059": "fc83969ab566fc75e42240ac61cadf5a05d4ca707ac81f9963227572efe0bba1",
    "dms-060": "91b24877b8765766153e621e162c335a445e4cf8f1a57a22ca9a5304fbe95332",
    "dms-061": "6de1d0a9b7f2bb2725d04efd0a32d5e769026dc2a0f47b66bb20583da1b22207",
    "dms-062": "95098c73f0d3dd7f07985ebf060d3033d94e7eea65e9cb0e188f11c271c4e9bc",
    "dms-063": "68d3faddba25781145ddd9af6891d77549178881487fe3c27f971e8420cc443d",
    "kasko-4": "a8c1b8e39134f7f5fb6ed5490e8f0cbda9f5021bcbe40941ac06a5d2d6821fa4",
    "kasko-14": "6bc1b34abd4f53e3f5d9a0950f1624971233a8a1b323482b692c84f538ad208b",
    "osago-002": "122726c8efb07750353f152b7c1ee6b8848d34fd5756db891122c92db0f6f73e",
    "osago-003": "08ecee24317efb8bacd21d8353a70bcda02338e8431a5f58c4d90931df6f7b2d",
    "osago-013": "d5c5627b955f0835be611abb4931a33dc372150453c1f6c071ae94a8295fdba1",
    "osago-014": "75bc6f564b4cc7570db14705b945a10c2c9e52815c45901353f7bbabb4f593b5",
    "osago-015": "64dbe0e05fffcadba9303f75e09bbe0f104ffd880c6d2796da12b07aa040fedc",
    "osago-017": "2d06fb2ee579e30c05001f92017b98f2dcc73d8d8b21d6f8fc9f03ebad842079",
    "osago-018": "c773d9da4a3a39c511ca2d848020805d886676fdbb439b4699e3b11230aea318",
    "osago-019": "821f403117bd458bf352a1641ff310b12b827cf37214697672ce0be01957ab0f",
    "osago-020": "a8b1612dc857921298d24a601b7826e4efaeeb2dfea004e6c75cc4ddc5ba7f6e",
    "osago-021": "2ab032198f38877e4c1153a529fe0560f13297f60c1362a7b8f538a3d58db60f",
    "osago-022": "271adb69cd0def787adf207c99bd46811d199293bcd0939f8fc4b07c2a381dbb"
}
