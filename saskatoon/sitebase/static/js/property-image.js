document.addEventListener("DOMContentLoaded", function() {
    // Lighbox Handlers
    const triggers = document.querySelectorAll('#imageCarousel .lightbox-trigger');
    if (!triggers.length) return;

    const $modal = $('#imageLightboxModal');
    const $lightboxCarousel = $('#lightboxCarousel');

    triggers.forEach(img => {
        img.addEventListener('click', function() {
            const slideIndex = parseInt(this.getAttribute('data-slide-index'), 10);

            $modal.modal('show');

            if (!isNaN(slideIndex)) {
                $lightboxCarousel.carousel(slideIndex);
            }
        });
    });

    $modal.on('shown.bs.modal', function () {
        $lightboxCarousel.focus();
    });

    // Reopen the lightbox on an image (fragment set by the upload and update views)
    const hashMatch = window.location.hash.match(/^#image-(\d+)$/);
    if (hashMatch) {
        const trigger = document.querySelector(
            `#imageCarousel .lightbox-trigger[data-image-id="${hashMatch[1]}"]`
        );
        if (trigger) trigger.click();
        // Drop the fragment so a refresh doesn't reopen the lightbox
        history.replaceState(null, '', window.location.pathname + window.location.search);
    }

    // Description editor handlers
    function editorParts(cell) {
        return {
            view: cell.querySelector('.image-description-view'),
            form: cell.querySelector('.image-edit-form'),
            textarea: cell.querySelector('.image-edit-textarea'),
            actions: cell.querySelector('.image-edit-actions'),
            toggle: cell.querySelector('.image-edit-toggle')
        };
    }

    function isDirty(p) {
        return p.textarea.value.trim() !== p.textarea.defaultValue;
    }

    // Save and cancel only show once the description differs from the stored one
    function syncActions(cell) {
        const p = editorParts(cell);
        p.actions.hidden = !isDirty(p);
    }

    function openEditor(cell) {
        const p = editorParts(cell);
        p.view.hidden = true;
        p.form.hidden = false;
        p.textarea.focus();
        const end = p.textarea.value.length;
        p.textarea.setSelectionRange(end, end);
    }

    function closeEditor(cell, restoreFocus) {
        const p = editorParts(cell);
        if (!p.form || p.form.hidden) return;
        p.textarea.value = p.textarea.defaultValue; // discard unsaved edits
        syncActions(cell);
        if (!p.view) return; // no description yet: the form stays open
        p.form.hidden = true;
        p.view.hidden = false;
        if (restoreFocus) p.toggle.focus();
    }

    function closeAllEditors() {
        document.querySelectorAll('.image-description-cell').forEach(cell => closeEditor(cell, false));
    }

    document.querySelectorAll('.image-edit-toggle').forEach(btn => {
        btn.addEventListener('click', () => openEditor(btn.closest('.image-description-cell')));
    });

    document.querySelectorAll('.image-edit-textarea').forEach(textarea => {
        textarea.addEventListener('input', () => syncActions(textarea.closest('.image-description-cell')));
    });

    document.querySelectorAll('.image-edit-cancel').forEach(btn => {
        btn.addEventListener('click', () => closeEditor(btn.closest('.image-description-cell'), true));
    });

    // A click outside an unchanged editor closes it
    document.addEventListener('pointerdown', function(e) {
        document.querySelectorAll('.image-description-cell').forEach(cell => {
            const p = editorParts(cell);
            if (p.form && !p.form.contains(e.target) && !isDirty(p)) closeEditor(cell, false);
        });
    });

    // Capture phase so Escape cancels the edit instead of closing the modal
    document.addEventListener('keydown', function(e) {
        if (e.key === 'Escape' && e.target.classList.contains('image-edit-textarea')) {
            const cell = e.target.closest('.image-description-cell');
            if (!editorParts(cell).view) return; // no description yet: let Escape close the modal
            e.preventDefault();
            e.stopPropagation();
            closeEditor(cell, true);
        }
    }, true);

    $lightboxCarousel.on('slide.bs.carousel', closeAllEditors);
    $modal.on('hidden.bs.modal', closeAllEditors);

});
