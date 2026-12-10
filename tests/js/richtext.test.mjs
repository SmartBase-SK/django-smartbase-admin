import assert from 'node:assert/strict'
import { before, test } from 'node:test'
import { JSDOM } from 'jsdom'

let createEditor
let editorValue

before(async () => {
    const dom = new JSDOM('<!doctype html><html><body></body></html>', {
        pretendToBeVisual: true,
        url: 'http://localhost/',
    })
    for (const key of Object.getOwnPropertyNames(dom.window)) {
        if (key in globalThis) continue
        try {
            globalThis[key] = dom.window[key]
        } catch {
            // Some window accessors refuse to be copied and are not needed.
        }
    }
    globalThis.window = dom.window
    await import('../../src/django_smartbase_admin/static/sb_admin/src/js/richtext.js')
    ;({createEditor, editorValue} = window.SBAdminRichText)
})

function editorFor(content) {
    const element = document.createElement('div')
    document.body.appendChild(element)
    return createEditor({element, content})
}

function roundTrip(content) {
    return editorValue(editorFor(content))
}

test('keeps a microdata FAQ built from details and summary', () => {
    const faq = '<div itemscope="" itemtype="https://schema.org/FAQPage">'
        + '<details itemscope="" itemprop="mainEntity" itemtype="https://schema.org/Question">'
        + '<summary itemprop="name">Question?</summary>'
        + '<div itemscope="" itemprop="acceptedAnswer" itemtype="https://schema.org/Answer">'
        + '<div itemprop="text"><p>Answer</p></div></div></details></div>'

    assert.equal(roundTrip(faq), faq)
})

test('keeps classes, inline styles and unknown inline tags', () => {
    const html = '<p class="lead" style="font-size: 20px; text-align: center;">'
        + 'A <a class="btn btn-primary" style="padding: 4px;" href="/x">b</a> '
        + '<span class="note">c</span> m<sup>2</sup> <abbr title="Original">OE</abbr></p>'

    assert.equal(roundTrip(html), html)
})

test('toolbar styles replace the preserved ones instead of piling up', () => {
    const editor = editorFor(
        '<p style="font-size: 20px; text-align: center;">'
        + '<span style="color: #ff0000; font-size: 12px;">red</span></p>',
    )

    editor.chain().selectAll().setTextAlign('right').unsetColor().run()

    assert.equal(
        editorValue(editor),
        '<p style="font-size: 20px; text-align: right;">'
        + '<span style="font-size: 12px;">red</span></p>',
    )
})

test('keeps elements the editor cannot edit and shows them as placeholders', () => {
    const html = '<p>Icon <i class="fa fa-car"></i><meta itemprop="sku" content="1"></p>'
        + '<iframe src="https://www.youtube.com/embed/x"></iframe><hr><pre>  a\n  b</pre>'
    const editor = editorFor(html)

    assert.equal(editorValue(editor), html)
    assert.equal(editor.view.dom.querySelector('iframe, meta, i'), null)
    assert.deepEqual(
        Array.from(editor.view.dom.querySelectorAll('.sbadmin-richtext__raw-html'), (node) => node.textContent),
        ['<i>', '<meta>', '<iframe>', '<hr>', '<pre>'],
    )
})

test('drops event handler attributes', () => {
    assert.equal(
        roundTrip('<p onclick="alert(1)" data-id="1">x <span onmouseover="alert(2)">y</span></p>'),
        '<p data-id="1">x <span>y</span></p>',
    )
})

test('a new paragraph after Enter does not copy the id', () => {
    const editor = editorFor('<p id="intro" class="lead">ab</p>')

    editor.chain().setTextSelection(3).splitBlock().insertContent('c').run()

    assert.equal(editorValue(editor), '<p id="intro" class="lead">ab</p><p>c</p>')
})

test('wraps text in a generic block only when it holds other blocks', () => {
    assert.equal(roundTrip('<div class="box">only <strong>text</strong></div>'), '<div class="box">only <strong>text</strong></div>')
    assert.equal(roundTrip('<section id="s"><h2>Title</h2><p>Body</p></section>'), '<section id="s"><h2>Title</h2><p>Body</p></section>')
})

test('keeps generic blocks inside list items', () => {
    const html = '<ul class="list"><li class="item"><div class="w"><p>x</p></div></li></ul>'

    assert.equal(roundTrip(html), html)
})

test('keeps empty blocks that carry attributes', () => {
    const html = '<div class="spacer"></div><p>x</p>'

    assert.equal(roundTrip(html), html)
})

test('images without a width keep their natural size', () => {
    assert.equal(
        roundTrip('<p><img src="/a.png" class="hero" alt="a"></p>'),
        '<p><img class="hero" src="/a.png" alt="a"></p>',
    )
    assert.equal(
        roundTrip('<p><img src="/a.png" alt="a" style="width: 50%"></p>'),
        '<p><img src="/a.png" alt="a" style="width: 50%;"></p>',
    )
})
