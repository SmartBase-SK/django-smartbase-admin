import { Extension, Mark, Node } from '@tiptap/core'

const GENERIC_BLOCK_TAGS = [
    'address', 'article', 'aside', 'blockquote', 'center', 'dd', 'details', 'dialog', 'div', 'dl',
    'dt', 'fieldset', 'figcaption', 'figure', 'footer', 'h1', 'header', 'hgroup', 'legend', 'main',
    'nav', 'search', 'section', 'summary',
]
const GENERIC_INLINE_TAGS = [
    'a', 'abbr', 'acronym', 'bdi', 'bdo', 'big', 'cite', 'code', 'data', 'del', 'dfn', 'font', 'ins',
    'kbd', 'label', 'mark', 'q', 's', 'samp', 'small', 'span', 'strike', 'sub', 'sup', 'time', 'tt',
    'var',
]
const RAW_TAGS = [
    'audio', 'button', 'canvas', 'embed', 'form', 'hr', 'iframe', 'input', 'link', 'map', 'math',
    'meta', 'meter', 'noscript', 'object', 'output', 'picture', 'pre', 'progress', 'script',
    'select', 'style', 'svg', 'template', 'textarea', 'video', 'wbr',
]
const EMPTY_TAGS = [...GENERIC_BLOCK_TAGS, ...GENERIC_INLINE_TAGS, 'b', 'em', 'i', 'strong', 'u']
const BLOCK_CHILD_TAGS = new Set([
    ...GENERIC_BLOCK_TAGS, ...RAW_TAGS, 'h2', 'h3', 'h4', 'h5', 'h6', 'li', 'ol', 'p', 'table', 'ul',
])
const TEXTBLOCK_CONTEXT = 'paragraph/|heading/|htmlTextBlock/'
const RAW_PRIORITY = 1001

// Attributes and style properties that another extension already turns into node attributes.
const HANDLED_ATTRIBUTES = {
    link: ['href', 'target', 'rel', 'class', 'title'],
    orderedList: ['start', 'type'],
    tableCell: ['colspan', 'rowspan', 'colwidth', 'data-colwidth', 'align'],
    tableHeader: ['colspan', 'rowspan', 'colwidth', 'data-colwidth', 'align'],
    studioFilerImage: ['src', 'alt', 'width', 'height', 'loading', 'data-filer-image-id'],
    ordinaryImage: ['src', 'alt', 'title', 'loading', 'width', 'height'],
}
const HANDLED_STYLES = {
    paragraph: ['text-align'],
    heading: ['text-align'],
    textStyle: ['color', 'text-transform'],
    tableCell: ['text-align'],
    tableHeader: ['text-align'],
    studioFilerImage: ['width', 'height'],
    ordinaryImage: ['width', 'height'],
}
const PRESERVED_ATTRIBUTE_TYPES = [
    'paragraph', 'heading', 'bulletList', 'orderedList', 'listItem', 'table', 'tableRow',
    'tableCell', 'tableHeader', 'studioFilerImage', 'ordinaryImage', 'bold', 'italic', 'underline',
    'link', 'textStyle',
]

function withoutStyleProperties(style, properties) {
    if (!properties.length) return style.trim()
    return style.split(';')
        .map((declaration) => declaration.trim())
        .filter((declaration) => {
            const separator = declaration.indexOf(':')
            if (separator === -1) return false
            const property = declaration.slice(0, separator).trim().toLowerCase()
            return !properties.includes(property)
        })
        .join('; ')
}

// Event handlers never reach the storefront and would run inside the admin editor.
function isEventHandler(name) {
    return name.toLowerCase().startsWith('on')
}

function elementAttributes(element, handledAttributes = [], handledStyles = []) {
    const attributes = {}
    Array.from(element.attributes).forEach(({name, value}) => {
        if (handledAttributes.includes(name) || isEventHandler(name)) return
        if (name === 'style') {
            const style = withoutStyleProperties(value, handledStyles)
            if (style) attributes.style = style
            return
        }
        attributes[name] = value
    })
    return Object.keys(attributes).length ? attributes : null
}

function hasBlockChild(element) {
    return Array.from(element.children).some((child) => BLOCK_CHILD_TAGS.has(child.tagName.toLowerCase()))
}

function tagAttribute(fallback) {
    return {
        default: fallback,
        parseHTML: (element) => element.tagName.toLowerCase(),
        rendered: false,
    }
}

function attributesAttribute() {
    return {
        default: null,
        parseHTML: (element) => elementAttributes(element),
        rendered: false,
        keepOnSplit: false,
    }
}

function tagNodeView(className) {
    return ({node}) => {
        const dom = document.createElement('div')
        dom.className = className
        dom.dataset.htmlTag = node.attrs.tag
        return {dom, contentDOM: dom}
    }
}

export const HtmlAttributes = Extension.create({
    name: 'htmlAttributes',

    addGlobalAttributes() {
        return PRESERVED_ATTRIBUTE_TYPES.map((type) => ({
            types: [type],
            attributes: {
                htmlAttributes: {
                    default: null,
                    keepOnSplit: false,
                    parseHTML: (element) => elementAttributes(
                        element,
                        HANDLED_ATTRIBUTES[type],
                        HANDLED_STYLES[type],
                    ),
                    renderHTML: (attributes) => attributes.htmlAttributes || {},
                },
            },
        }))
    },
})

export const HtmlBlock = Node.create({
    name: 'htmlBlock',
    group: 'block',
    content: 'block+',
    defining: true,

    addAttributes() {
        return {tag: tagAttribute('div'), attributes: attributesAttribute()}
    },

    parseHTML() {
        return GENERIC_BLOCK_TAGS.map((tag) => ({
            tag,
            getAttrs: (element) => (hasBlockChild(element) ? null : false),
        }))
    },

    renderHTML({node}) {
        return [node.attrs.tag, node.attrs.attributes || {}, 0]
    },

    addNodeView() {
        return tagNodeView('sbadmin-richtext__html-block')
    },
})

export const HtmlTextBlock = Node.create({
    name: 'htmlTextBlock',
    group: 'block',
    content: 'inline*',
    defining: true,

    addAttributes() {
        return {tag: tagAttribute('div'), attributes: attributesAttribute()}
    },

    parseHTML() {
        return GENERIC_BLOCK_TAGS.map((tag) => ({
            tag,
            getAttrs: (element) => (hasBlockChild(element) ? false : null),
        }))
    },

    renderHTML({node}) {
        return [node.attrs.tag, node.attrs.attributes || {}, 0]
    },

    addNodeView() {
        return tagNodeView('sbadmin-richtext__html-block sbadmin-richtext__html-block--text')
    },
})

export const HtmlInline = Mark.create({
    name: 'htmlInline',
    excludes: '',

    addAttributes() {
        return {tag: tagAttribute('span'), attributes: attributesAttribute()}
    },

    parseHTML() {
        return GENERIC_INLINE_TAGS.map((tag) => ({
            tag,
            getAttrs: (element) => {
                // TextStyle and Link own styled spans and links with a target.
                if (tag === 'span' && element.hasAttribute('style')) return false
                if (tag === 'a' && element.hasAttribute('href')) return false
                return null
            },
        }))
    },

    renderHTML({mark}) {
        return [mark.attrs.tag, mark.attrs.attributes || {}, 0]
    },
})

function rawHtmlLabel(html) {
    const tag = html.match(/^<([a-z0-9-]+)/i)?.[1]?.toLowerCase() || 'html'
    return `<${tag}>`
}

function isRawElement(element) {
    const tag = element.tagName.toLowerCase()
    if (RAW_TAGS.includes(tag)) return true
    return EMPTY_TAGS.includes(tag) && !element.hasChildNodes() && element.attributes.length > 0
}

function rawHtmlNode({name, inline}) {
    const tags = [...new Set([...RAW_TAGS, ...EMPTY_TAGS])]
    return Node.create({
        name,
        group: inline ? 'inline' : 'block',
        inline,
        atom: true,
        selectable: true,
        draggable: true,

        addAttributes() {
            return {
                html: {
                    default: '',
                    parseHTML: (element) => element.outerHTML,
                    rendered: false,
                },
            }
        },

        parseHTML() {
            return tags.map((tag) => ({
                tag,
                priority: inline ? RAW_PRIORITY + 1 : RAW_PRIORITY,
                ...(inline ? {context: TEXTBLOCK_CONTEXT} : {}),
                getAttrs: (element) => (isRawElement(element) ? null : false),
            }))
        },

        renderHTML({node}) {
            const template = document.createElement('template')
            template.innerHTML = node.attrs.html
            return template.content.firstElementChild || [inline ? 'span' : 'div', {}]
        },

        addNodeView() {
            return ({node}) => {
                const dom = document.createElement(inline ? 'span' : 'div')
                dom.className = 'sbadmin-richtext__raw-html'
                dom.contentEditable = 'false'
                dom.textContent = rawHtmlLabel(node.attrs.html)
                dom.title = node.attrs.html
                return {dom}
            }
        },
    })
}

export const RawHtmlBlock = rawHtmlNode({name: 'rawHtmlBlock', inline: false})
export const RawHtmlInline = rawHtmlNode({name: 'rawHtmlInline', inline: true})

export function htmlPreservingExtensions() {
    return [HtmlBlock, HtmlTextBlock, HtmlInline, RawHtmlBlock, RawHtmlInline]
}
