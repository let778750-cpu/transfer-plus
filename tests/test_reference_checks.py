import unittest
from types import SimpleNamespace

import pymupdf as fitz
from rmb.reference_checks import audit_reference_page, restore_reference_links, running_margins


def make(pages, target_url=None, rotation=0):
    doc = fitz.open()
    areas = {}
    for i, (first, second, outside) in enumerate(pages):
        page = doc.new_page(width=440, height=650)
        page.insert_text((38,30), "Journal of Examples")
        page.insert_text((208,624), str(10+i))
        page.insert_text((40,190), first)
        page.insert_text((240,190), second)
        if outside:
            page.insert_text((40,410), outside)
        if target_url:
            rect = page.search_for(first)[0]
            page.insert_link({"kind":fitz.LINK_URI, "from":rect, "uri":target_url})
        page.set_rotation(rotation)
        areas[i] = [(35,175,200,199), (235,175,405,199)]
    data = doc.tobytes()
    doc.close()
    return fitz.open(stream=data,filetype="pdf"), areas


class BibliographyReadbackTests(unittest.TestCase):
    def test_margins_and_mixed_appendix(self):
        pages = [("A. Example. Title.", "B. Other. Second.", ""),
                 ("C. Author. Work.", "D. Name. Results.", "Appendix A")]
        source, by_page = make(pages)
        with source, fitz.open(stream=source.tobytes(),filetype="pdf") as dest:
            margins = running_margins(source,by_page)
            self.assertEqual(audit_reference_page(source[0],dest[0],by_page[0],margins),(True,[]))
            self.assertEqual(audit_reference_page(source[1],dest[1],by_page[1],margins),(False,[]))
            self.assertEqual(audit_reference_page(source[1],dest[1],[]),(False,[]))

    def test_swapping_columns_or_altering_citation_is_reported(self):
        pages = [("Author. 2014.", "Title A.", "Body")]
        src, boxes = make(pages)
        out, _ = make([("Title A.", "Author. 2014.", "Translated body")])
        with src,out:
            only, issues = audit_reference_page(src[0],out[0],boxes[0])
            self.assertFalse(only)
            self.assertEqual([(v["page"],v["reason"]) for v in issues],[(1,"reference_text_changed")]*2)

    def test_only_identical_printed_links_are_restored_and_idempotent(self):
        url = "https://doi.org/10.9999/sample"
        pages = [("Author. DOI.", "Second title.", "Body")]
        for rotate in (0,90):
            with self.subTest(rotate=rotate):
                src, by_page = make(pages,url,rotate)
                out, _ = make(pages,None,rotate)
                with src, out:
                    self.assertTrue(any(i["reason"]=="reference_link_changed"
                                        for i in audit_reference_page(src[0],out[0],by_page[0])[1]))
                    self.assertEqual(restore_reference_links(src,out,by_page),1)
                    with fitz.open(stream=out.tobytes(),filetype="pdf") as reopened:
                        self.assertEqual(restore_reference_links(src,reopened,by_page),0)
                        self.assertEqual(audit_reference_page(src[0],reopened[0],by_page[0])[1],[])
                        self.assertEqual(len(reopened[0].get_links()),1)

    def test_native_ligature_tail_and_adjacent_ledger_char_have_same_origin(self):
        def page(glyphs):
            spans = [{"chars":[{"c":letter, "origin":(x,60), "bbox":(x,50,x+width,62)}]}
                     for letter,x,width in glyphs]
            line = {"dir":(1,0), "bbox":(20,50,55,62), "spans":spans}
            frame = fitz.Rect(0,0,200,170)
            return SimpleNamespace(get_text=lambda *a,**kw: {"blocks":[{"lines":[line]}]},
                                   get_links=lambda: [], get_textbox=lambda r:"office",
                                   cropbox_position=fitz.Point(0,0),rect=frame,mediabox=frame,cropbox=frame,
                                   number=0, rotation=0,derotation_matrix=fitz.Matrix(1,1))
        # Native 'ffi' has one advance, followed by two virtual characters.
        # Splitting fresh font spans can change enumeration of co-located tails.
        src = page([("o",20,5),("f",25,8),("f",33,0),("i",33,0),("c",33,5),("e",38,5)])
        dst = page([("o",20,5),("f",25,8),("c",32.8,5),("f",33,0),("i",33,0),("e",38,5)])
        missing = page([("o",20,5),("f",25,8),("c",32.8,5),("f",33,0),("e",38,5)])
        rects = [(15,45,60,70)]
        self.assertEqual(audit_reference_page(src,dst,rects),(True,[]))
        self.assertEqual(audit_reference_page(src,missing,rects)[1][0]["reason"],"reference_text_changed")

    def test_conflicting_or_nonweb_or_unconfirmed_links_are_not_inserted(self):
        lines = [("A. Title.", "B. Title.", "Body")]
        src, areas = make(lines,"https://example.org/cited")
        out,_ = make(lines,"https://example.net/different")
        unsafe,_ = make(lines,"file:///local.pdf")
        changed,_ = make([("X. Changed.", "B. Title.","Body")])
        with src,out,unsafe,changed:
            self.assertEqual(restore_reference_links(src,out,areas),0)
            self.assertEqual(restore_reference_links(unsafe,changed,areas),0)
            self.assertEqual(restore_reference_links(src,changed,areas),0)
            self.assertEqual(restore_reference_links(src,changed,{0:[areas[0][1]]}),0)
            self.assertEqual(len(out[0].get_links()),1)
