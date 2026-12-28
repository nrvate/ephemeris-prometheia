// SPDX-License-Identifier: GPL-2.0-or-later
//
// prometheia-catalog-subset (tools/convert/subset_main.cpp), run as a
// subprocess on the in-tree sample catalog: a cut holds exactly the bodies
// its list names, each record as the source has it, the same list gives the
// same bytes, and a line naming no body stops the cut.
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <string>
#include <sys/wait.h>
#include <unistd.h>

#include <prometheia/catalog.hpp>
#include <prometheia/cbor.hpp>

#include <doctest/doctest.h>

using namespace prometheia;
using prometheia::CborValue;
namespace fs = std::filesystem;

namespace {

fs::path temp_path(const std::string& stem) {
    return fs::temp_directory_path() /
           ("prometheia-subset-" + std::to_string(::getpid()) + "-" + stem);
}

std::string slurp(const fs::path& path) {
    std::ifstream f(path, std::ios::binary);
    return std::string(std::istreambuf_iterator<char>(f), {});
}

int run_subset(const fs::path& list, const fs::path& out, std::string& err,
               const std::string& overlays = "") {
    const fs::path err_path = temp_path("stderr");
    const std::string cmd = std::string(SUBSET_BIN) + " " + PROMETHEIA_SOURCE_DIR +
                            "/tests/data/sample-100.epm " + overlays + list.string() + " -o " +
                            out.string() + " >/dev/null 2>" + err_path.string();
    const int st = std::system(cmd.c_str());
    err = slurp(err_path);
    fs::remove(err_path);
    return WIFEXITED(st) ? WEXITSTATUS(st) : -1;
}

void write(const fs::path& p, const std::string& text) {
    std::ofstream(p) << text;
}

} // namespace

TEST_CASE("catalog_subset_copies_exactly_the_listed_bodies") {
    const std::string source = std::string(PROMETHEIA_SOURCE_DIR) + "/tests/data/sample-100.epm";
    auto src = catalog::Reader::open(source);
    REQUIRE(src.ok());

    const fs::path list = temp_path("list.txt"), out = temp_path("out.epm"),
                   again = temp_path("again.epm");
    // A name, a number with a comment, a name in another case, a blank line.
    write(list, "Ceres\n2   # Pallas, by number\n\nVESTA\n");
    std::string err;
    REQUIRE(run_subset(list, out, err) == 0);
    auto cut = catalog::Reader::open(out.string());
    REQUIRE(cut.ok());
    CHECK(cut.value().record_count() == 3);

    int seen = 0;
    auto each = cut.value().for_each([&](const catalog::Record& r, const catalog::Names& n) {
        auto s = src.value().lookup(r.spkid);
        REQUIRE(s.ok());
        const catalog::Record& w = s.value();
        const catalog::Names sn = catalog::record_names(src.value().name_pool(), w);
        CHECK(n.pdes == sn.pdes);
        CHECK(n.name == sn.name);
        CHECK(r.body_class == w.body_class);
        CHECK(r.flags == w.flags);
        CHECK(r.epoch_jtdb == w.epoch_jtdb);
        CHECK(r.a_au == w.a_au);
        CHECK(r.e == w.e);
        CHECK(r.inc_rad == w.inc_rad);
        CHECK(r.node_rad == w.node_rad);
        CHECK(r.argp_rad == w.argp_rad);
        CHECK(r.mean_anom_rad == w.mean_anom_rad);
        for (int i = 0; i < 6; ++i)
            CHECK(r.sigmas[i] == w.sigmas[i]);
        CHECK(r.h_mag == w.h_mag);
        CHECK(r.g_slope == w.g_slope);
        CHECK(r.diameter_km == w.diameter_km);
        ++seen;
    });
    CHECK(each.ok());
    CHECK(seen == 3);

    // The same list, the same bytes: what lets a cut be pinned.
    REQUIRE(run_subset(list, again, err) == 0);
    CHECK(slurp(out) == slurp(again));

    // A line naming no body stops the cut, and says which line.
    write(list, "Ceres\nNo Such Body\n");
    CHECK(run_subset(list, again, err) == 1);
    CHECK(err.find(":2: 'No Such Body' matches no body") != std::string::npos);
    // --skip-missing names it and cuts the rest.
    {
        const fs::path err_path = temp_path("stderr-skip");
        const std::string cmd = std::string(SUBSET_BIN) + " " + PROMETHEIA_SOURCE_DIR +
                                "/tests/data/sample-100.epm " + list.string() + " -o " +
                                again.string() + " --skip-missing >/dev/null 2>" +
                                err_path.string();
        const int st = std::system(cmd.c_str());
        CHECK((WIFEXITED(st) && WEXITSTATUS(st) == 0));
        CHECK(slurp(err_path).find("'No Such Body' matches no body (skipped)") !=
              std::string::npos);
        fs::remove(err_path);
        auto skipped = catalog::Reader::open(again.string());
        REQUIRE(skipped.ok());
        CHECK(skipped.value().record_count() == 1);
    }

    fs::remove(list);
    fs::remove(out);
    fs::remove(again);
}

// A base and an overlay, as the engine stacks them: the overlay's record of
// a body replaces the base's whole, names included, so a body renamed there
// answers to its new name only and carries the overlay's orbit.
TEST_CASE("catalog_subset_stacks_overlays_newest_wins") {
    const std::string source = std::string(PROMETHEIA_SOURCE_DIR) + "/tests/data/sample-100.epm";
    auto src = catalog::Reader::open(source);
    REQUIRE(src.ok());
    auto ceres = src.value().lookup(20000001);
    REQUIRE(ceres.ok());
    catalog::Record renamed = ceres.value();
    renamed.a_au += 1e-6;

    const fs::path overlay = temp_path("overlay.epm"), list = temp_path("stack.txt"),
                   out = temp_path("stack.epm");
    {
        auto w = catalog::Writer::create(overlay.string(), catalog::WriterOptions{});
        REQUIRE(w.ok());
        REQUIRE(w.value().add(renamed, "1", "Ceres Renamed").ok());
        CborValue meta = CborValue::make_map();
        meta.items.push_back(CborValue::make_text("fetched_finished_utc"));
        meta.items.push_back(CborValue::make_text("2099-01-01T00:00:00Z"));
        REQUIRE(w.value().finish(std::move(meta)).ok());
    }
    std::string err;
    write(list, "Ceres Renamed\nPallas\n");
    REQUIRE(run_subset(list, out, err, overlay.string() + " ") == 0);
    auto cut = catalog::Reader::open(out.string());
    REQUIRE(cut.ok());
    CHECK(cut.value().record_count() == 2);
    auto got = cut.value().lookup(20000001);
    REQUIRE(got.ok());
    CHECK(got.value().a_au == renamed.a_au);
    CHECK(catalog::record_names(cut.value().name_pool(), got.value()).name == "Ceres Renamed");

    // --all folds the overlay into the base: every body, the newest record
    // of each, in one catalog that needs nothing stacked.
    REQUIRE(run_subset("--all", out, err, overlay.string() + " ") == 0);
    auto folded = catalog::Reader::open(out.string());
    REQUIRE(folded.ok());
    CHECK(folded.value().record_count() == src.value().record_count());
    auto f = folded.value().lookup(20000001);
    REQUIRE(f.ok());
    CHECK(f.value().a_au == renamed.a_au);
    auto pallas = folded.value().lookup(20000002);
    REQUIRE(pallas.ok());
    CHECK(pallas.value().a_au == src.value().lookup(20000002).value().a_au);
    // Its pull ends with the overlay's, not the base's.
    const CborValue* base_end = src.value().metadata().find("fetched_finished_utc");
    REQUIRE(base_end != nullptr);
    CHECK(base_end->text < "2099");
    const CborValue* fold_end = folded.value().metadata().find("fetched_finished_utc");
    REQUIRE(fold_end != nullptr);
    CHECK(fold_end->text == "2099-01-01T00:00:00Z");

    // Folded again, the output names its own inputs, and each key once.
    const fs::path twice = temp_path("twice.epm");
    const std::string cmd = std::string(SUBSET_BIN) + " " + out.string() + " --all -o " +
                            twice.string() + " >/dev/null";
    const int st = std::system(cmd.c_str());
    REQUIRE((WIFEXITED(st) && WEXITSTATUS(st) == 0));
    auto second = catalog::Reader::open(twice.string());
    REQUIRE(second.ok());
    const CborValue& meta2 = second.value().metadata();
    int named = 0, counted = 0;
    for (size_t i = 0; i + 1 < meta2.items.size(); i += 2) {
        named += meta2.items[i].text == "subset_of";
        counted += meta2.items[i].text == "subset_of_records";
    }
    CHECK(named == 1);
    CHECK(counted == 1);
    REQUIRE(meta2.find("subset_of") != nullptr);
    CHECK(meta2.find("subset_of")->text == out.filename().string());
    fs::remove(twice);

    // The base's old name no longer names anything.
    write(list, "Ceres\n");
    CHECK(run_subset(list, out, err, overlay.string() + " ") == 1);
    CHECK(err.find("'Ceres' matches no body") != std::string::npos);

    fs::remove(overlay);
    fs::remove(list);
    fs::remove(out);
}

// A body's thrust terms go with its newest record. The overlay
// that brings them is folded in silence; a later one without them (a refresh)
// is the way to lose them, so that fold names the body.
TEST_CASE("catalog_subset_says_when_a_fold_loses_thrust_terms") {
    auto src =
        catalog::Reader::open(std::string(PROMETHEIA_SOURCE_DIR) + "/tests/data/sample-100.epm");
    REQUIRE(src.ok());
    auto ceres = src.value().lookup(20000001);
    REQUIRE(ceres.ok());
    const fs::path terms = temp_path("terms.epm"), plain = temp_path("plain.epm"),
                   out = temp_path("terms-fold.epm");
    const auto overlay = [&](const fs::path& path, bool with) {
        catalog::Record r = ceres.value();
        if (with) {
            r.flags |= catalog::RecordFlags::kThrust;
            r.thrust.a2 = -3e-14;
        }
        auto w = catalog::Writer::create(path.string(), catalog::WriterOptions{});
        REQUIRE(w.ok());
        REQUIRE(w.value().add(r, "1", "Ceres").ok());
        CborValue meta = CborValue::make_map();
        for (const char* s : {"overlay", "thrust", "fetched_finished_utc", "2099-01-01T00:00:00Z"})
            meta.items.push_back(CborValue::make_text(s));
        REQUIRE(w.value().finish(std::move(meta)).ok());
    };
    overlay(terms, true);
    overlay(plain, false);
    const auto folded_a2 = [&] {
        auto f = catalog::Reader::open(out.string());
        REQUIRE(f.ok());
        auto r = f.value().lookup(20000001);
        REQUIRE(r.ok());
        return r.value().has(catalog::RecordFlags::kThrust) ? r.value().thrust.a2 : 0.0;
    };
    std::string err;
    REQUIRE(run_subset("--all", out, err, plain.string() + " " + terms.string() + " ") == 0);
    CHECK(err.empty());
    CHECK(folded_a2() == -3e-14);
    {
        // An overlay of a few bodies' terms does not date the whole catalog.
        auto f = catalog::Reader::open(out.string());
        REQUIRE(f.ok());
        const CborValue* end = f.value().metadata().find("fetched_finished_utc");
        REQUIRE(end != nullptr);
        CHECK(end->text < "2099");
    }
    REQUIRE(run_subset("--all", out, err, terms.string() + " " + plain.string() + " ") == 0);
    CHECK(err.find("1 bodies lose their thrust terms to a later catalog (1)") != std::string::npos);
    CHECK(folded_a2() == 0.0);
    for (const fs::path& p : {terms, plain, out})
        fs::remove(p);
}

// A pull's directory holds a body with a thrust twice: the sweep's row, which
// cannot carry it, and the single-object API's whole one. The whole one is
// taken whichever shard is read first, and it is not a duplicate.
TEST_CASE("convert_takes_the_row_with_the_thrust") {
    const std::string head = "# fields: kind\tspkid\tpdes\tepoch\te\ta\ti\tom\tw\tma";
    const std::string terms = "\tA1\tA2\tA3\tDT\tALN\tNK\tNM\tNN\tR0";
    const std::string sweep = head + "\na\t20000007\t7\t2461000.5\t0.2\t2.5\t5\t10\t20\t30\n" +
                              "a\t20000008\t8\t2461000.5\t0.1\t2.2\t5\t10\t20\t30\n";
    const std::string whole = head + terms +
                              "\na\t20000007\t7\t2461200.5\t0.2\t2.6\t5\t10\t20\t30" +
                              "\t0\t-3e-14\t0\t0\t1\t0\t2\t5.093\t1\n";
    for (const char* name : {"a.tsv", "z.tsv"}) { // read before the sweep's, and after
        const fs::path dir = temp_path("raw"), out = temp_path("raw.epm");
        fs::create_directory(dir);
        write(dir / "part-a-000000000.tsv", sweep);
        write(dir / name, whole);
        const std::string cmd =
            std::string(CONVERT_BIN) + " " + dir.string() + " -o " + out.string() + " >/dev/null";
        const int st = std::system(cmd.c_str());
        REQUIRE((WIFEXITED(st) && WEXITSTATUS(st) == 0));
        auto cat = catalog::Reader::open(out.string());
        REQUIRE(cat.ok());
        CHECK(cat.value().record_count() == 2);
        auto r = cat.value().lookup(20000007);
        REQUIRE(r.ok());
        CHECK(r.value().a_au == 2.6);
        CHECK(r.value().thrust.a2 == -3e-14);
        CHECK(r.value().has(catalog::RecordFlags::kThrust));
        const CborValue* dupes = cat.value().metadata().find("spkid_dupes");
        REQUIRE(dupes != nullptr);
        CHECK(dupes->u == 0);
        fs::remove_all(dir);
        fs::remove(out);
    }
}

TEST_CASE("catalog_subset_names_a_body_reached_by_its_old_designation") {
    // A 1.2 overlay: a numbered body with its old provisional designation and
    // orbit class. A list line by the old designation is served, the cutter
    // says so on stderr (Astrolog's bundle records which body it got), and
    // the cut carries both fields.
    const fs::path overlay = temp_path("overlay12.epm"), list = temp_path("old.txt"),
                   out = temp_path("old.epm");
    {
        auto src = catalog::Reader::open(std::string(PROMETHEIA_SOURCE_DIR) +
                                         "/tests/data/sample-100.epm");
        REQUIRE(src.ok());
        auto ceres = src.value().lookup(20000001);
        REQUIRE(ceres.ok());
        catalog::Record r = ceres.value();
        r.spkid = 20523794;
        r.orbit_class = catalog::OrbitClass::TNO;
        auto w = catalog::Writer::create(overlay.string(), catalog::WriterOptions{});
        REQUIRE(w.ok());
        REQUIRE(w.value().add(r, "523794", "", "2015 RR245").ok());
        REQUIRE(w.value().finish(CborValue::make_map()).ok());
    }
    write(list, "2015 RR245\nCeres\n");
    std::string err;
    REQUIRE(run_subset(list, out, err, overlay.string() + " ") == 0);
    CHECK(err.find("'2015 RR245' -> 523794 (old designation)") != std::string::npos);
    CHECK(err.find("Ceres") == std::string::npos); // reached by its name: nothing said
    auto cut = catalog::Reader::open(out.string());
    REQUIRE(cut.ok());
    auto got = cut.value().lookup(20523794);
    REQUIRE(got.ok());
    CHECK(got.value().orbit_class == catalog::OrbitClass::TNO);
    CHECK(catalog::record_names(cut.value().name_pool(), got.value()).prov_des == "2015 RR245");
    for (const fs::path& p : {overlay, list, out})
        fs::remove(p);
}
