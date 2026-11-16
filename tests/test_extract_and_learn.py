"""End-to-end checks on a freshly generated digital corpus."""
from fdi.learn import learn, total_score
from fdi.metrics import score_detection, score_extraction
from fdi.pipeline import process_pages
from fdi.vocab import Vocab


def run(truths, pages, vocab):
    results = process_pages(pages, vocab)
    ext = score_extraction([r.doc.model_dump(mode="json") for r in results], truths)
    det = score_detection([r.errors() for r in results], [set(t["planted"]) for t in truths])
    return ext, det


def test_known_vendors_are_read_cleanly(load):
    truths, pages = load("test_core")
    ext, det = run(truths, pages, Vocab())
    assert ext["doc_type_accuracy"] == 1.0
    assert ext["header_micro"]["f1"] >= 0.99
    assert ext["line_item_exact_match"] >= 0.99
    assert det["micro"]["recall"] >= 0.95 and det["false_alarm_rate_on_clean_documents"] <= 0.02


def test_unknown_vendors_are_sent_to_review_not_guessed(load):
    truths, pages = load("test_new")
    results = process_pages(pages, Vocab())
    assert all(r.doc.doc_type == "unknown" for r in results)
    assert all(r.needs_review for r in results)
    assert all(r.doc.doc_number is None for r in results)  # no label, no guess


def test_learning_from_corrections_lifts_unseen_vendors_without_hurting_known_ones(load, tmp_path):
    dev = load("dev"); fb = load("feedback"); new = load("test_new"); core = load("test_core")
    vocab = Vocab(tmp_path / "learned.json")
    before_new, _ = run(*new, vocab)
    before_core, _ = run(*core, vocab)
    verified = list(zip(dev[1], dev[0]))
    gate_before = total_score(verified, vocab)
    log = []
    report = learn(list(zip(fb[1], fb[0])), vocab, verified, log)
    after_new, det_new = run(*new, vocab)
    after_core, _ = run(*core, vocab)
    assert report["aliases_accepted"] == len(log) > 0
    assert after_new["header_micro"]["f1"] > before_new["header_micro"]["f1"] + 0.15
    assert after_new["doc_type_accuracy"] > 0.7          # only ~14 corrected documents in this small corpus
    assert after_core["header_micro"]["f1"] >= before_core["header_micro"]["f1"]
    assert total_score(verified, vocab) >= gate_before          # the regression gate held
    vocab.save()
    assert Vocab(tmp_path / "learned.json").count_learned() == len(log)


def test_a_mistaken_correction_does_not_pollute_the_vocabulary(load):
    """If a person 'corrects' the total to the subtotal's value, the proposed alias would make
    other verified documents worse, so the gate must refuse it."""
    dev = load("dev")
    vocab = Vocab()
    verified = list(zip(dev[1], dev[0]))
    base = total_score(verified, vocab)
    page, truth = verified[0]
    wrong = dict(truth, total=truth["subtotal"])
    report = learn([(page, wrong)], vocab, verified[1:])
    assert report["aliases_accepted"] == 0 and vocab.count_learned() == 0
    assert total_score(verified, vocab) == base
